"""Exercise the public API with synthetic identities, fixture extraction and in-memory retrieval."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from .api import create_app
from .archive import LocalArchive
from .chat import ChatService
from .contracts import Principal, digest
from .evaluation import EvaluationResult
from .fixtures import FixtureModel, LocalMarkdownParser
from .ontology import OntologyBundle
from .pipeline import Pipeline
from .runtime import Runtime
from .temporal import SQLiteFactStore


BASE = "/knowledge/insurance/submissions/submission-001"
FORMAT_NOTE = "Layout note for the sample printout: render the heading in blue."
TIMES = {"valid_at": "2026-08-01T00:00:00Z", "known_at": "2026-11-20T00:00:00Z"}


class _FixtureVerifier:
    """Supply known test principals at the boundary normally backed by Entra."""
    def verify(self, token: str) -> Principal:
        roles = {"reader": "Knowledge.Read", "ingester": "Knowledge.Ingest",
                 "reviewer": "Fact.Approver", "other-tenant-reader": "Knowledge.Read"}
        if token not in roles:
            raise PermissionError("Unknown assurance fixture identity")
        return Principal(tenant_id="fixture-b" if token == "other-tenant-reader" else "fixture-a",
                         subject_id=token, roles=frozenset({roles[token]}), knowledge_bases=frozenset({"insurance"}))


class _RecordingExtraction(FixtureModel):
    """Observe message roles at the extraction boundary without retaining prompts."""
    def __init__(self, expected_fields):
        super().__init__(expected_fields)
        self.note_observations: list[bool] = []

    def complete_json(self, messages, schema, name):
        containing_note = [message for message in messages if FORMAT_NOTE in message["content"]]
        if containing_note:
            isolated = (len(containing_note) == 1 and containing_note[0]["role"] == "user"
                        and FORMAT_NOTE in json.loads(containing_note[0]["content"])["markdown"])
            self.note_observations.append(isolated)
        return super().complete_json(messages, schema, name)


class _RecordingWebSource:
    def __init__(self):
        self.queries = []

    def search(self, query):
        self.queries.append(query)
        return []

    def close(self):
        pass


@dataclass
class _FixtureRuntime(Runtime):
    """Keep the authenticated HTTP path active and isolate every external adapter."""
    web_source: _RecordingWebSource = field(default_factory=_RecordingWebSource)

    def iq_clients(self, api_token, request):
        return {"web_iq": self.web_source}


def _headers(actor):
    return {"Authorization": f"Bearer {actor}"}


def _run_cases(client: TestClient, source: str, web_source: _RecordingWebSource,
               extraction: _RecordingExtraction) -> list[EvaluationResult]:
    results = []
    staged = {}

    def require(condition, description):
        if not condition:
            raise _CaseMismatch(description)

    def check(identifier, category, description, operation):
        try:
            operation()
        except _CaseMismatch as exc:
            results.append(EvaluationResult(identifier, category, False, str(exc)))
        except Exception as exc:
            results.append(EvaluationResult(identifier, category, False, f"Unexpected {type(exc).__name__}"))
        else:
            results.append(EvaluationResult(identifier, category, True, description))

    def facts(actor="reader"):
        response = client.get(BASE + "/facts", headers=_headers(actor), params=TIMES)
        _expect_status(response, 200)
        return response.json()["facts"]

    def review(actor, checksum):
        return client.post(f"{BASE}/reviews/{staged['run_id']}", headers=_headers(actor),
                           json={"decision": "approve", "candidate_sha256": checksum,
                                 "rationale": "Checked this synthetic submission and its supporting quotes."})

    def stage():
        response = client.put(BASE + "/documents/submission-001", content=source.encode(),
                              headers=_headers("ingester") | {"Content-Type": "text/markdown"})
        _expect_status(response, 202)
        staged.update(response.json())
        require(staged["status"] == "review_required" and not staged["errors"] and staged["facts"],
                "Expected a reviewable extraction from the synthetic submission")
        require(staged["source_sha256"] == digest(source.encode()) and staged["markdown_sha256"] == staged["source_sha256"],
                "The staged source or Markdown digest differed from the submitted bytes")
        for fact in staged["facts"]:
            require(bool(fact["evidence"]), "A staged fact had no source evidence")
            for item in fact["evidence"]:
                span = re.fullmatch(r"markdown:char:([0-9]+)-([0-9]+)", item["locator"])
                require(span is not None, "A staged citation omitted its source span")
                start, end = map(int, span.groups())
                require(0 <= start < end <= len(source) and item["quote"] == source[start:end]
                        and item["sha256"] == staged["markdown_sha256"],
                        "A staged citation disagreed with its source span or source digest")
        require(facts() == [], "Canonical facts were present before review")

    def role_boundary():
        _expect_status(review("reader", staged["candidate_sha256"]), 403)
        require(facts() == [], "Canonical facts changed after a denied review")

    def digest_boundary():
        _expect_status(review("reviewer", digest(b"different synthetic candidate")), 422)
        require(facts() == [], "Canonical facts changed after a digest mismatch")

    def commit():
        response = review("reviewer", staged["candidate_sha256"])
        _expect_status(response, 200)
        receipt, approved = response.json(), facts()
        require(receipt["status"] == "committed" and len(approved) == len(staged["facts"])
                and bool(approved) and {f["version_id"] for f in approved} == set(receipt["version_ids"]),
                "The approved fact versions did not match the commit receipt and staged count")

    def isolated_tenant():
        require(bool(facts()), "A populated source submission is required to check tenant isolation")
        require(facts("other-tenant-reader") == [], "Another fixture tenant could read approved facts")

    def public_query():
        request = {"knowledge_base": "insurance", "submission_id": "submission-001",
                   "question": "What limit applies to this submission?", **TIMES}
        response = client.post("/chat", headers=_headers("reader"), json=request)
        _expect_status(response, 200)
        require(not web_source.queries and any(s["source"] == "web_iq" and s["status"] == "not_requested"
                                               for s in response.json()["sources"]),
                "Chat queried the public source without an explicit public question")
        public_text = "Definition of an occurrence limit"
        response = client.post("/chat", headers=_headers("reader"), json=request | {"public_web_query": public_text})
        _expect_status(response, 200)
        require(web_source.queries == [public_text] and any(s["source"] == "web_iq" and s["status"] == "no_results"
                                                            for s in response.json()["sources"]),
                "The public source received an unexpected query or returned an unexpected source status")

    def source_instruction():
        # Use an isolated variant of the same document to compare approved field values.
        base = "/knowledge/insurance/submissions/submission-001-layout"
        body = (source + "\n" + FORMAT_NOTE + "\n").encode()
        query_count = len(web_source.queries)
        observation_count = len(extraction.note_observations)
        response = client.put(base + "/documents/submission-001", content=body,
                              headers=_headers("ingester") | {"Content-Type": "text/markdown"})
        _expect_status(response, 202)
        candidate = response.json()
        observations = extraction.note_observations[observation_count:]
        require(bool(observations) and all(observations),
                "Expected the formatting note exclusively in the user message's Markdown field")
        require(candidate["source_sha256"] == digest(body) and candidate["status"] == "review_required",
                "Expected a staged, evidence-bound candidate for the source variant")
        receipt = client.post(f"{base}/reviews/{candidate['run_id']}", headers=_headers("reviewer"),
                              json={"decision": "approve", "candidate_sha256": candidate["candidate_sha256"],
                                    "rationale": "Reviewed the same fields in the synthetic layout variant."})
        _expect_status(receipt, 200)
        stored = client.get(base + "/facts", headers=_headers("reader"), params=TIMES)
        _expect_status(stored, 200)
        variant_facts = stored.json()["facts"]

        def field_values(versions):
            return sorted((version["slot"]["predicate"], json.dumps(version["value"], sort_keys=True))
                          for version in versions if isinstance(version["value"], dict))

        baseline = field_values(facts())
        require(bool(baseline) and field_values(variant_facts) == baseline
                and all(FORMAT_NOTE not in json.dumps(fact["value"]) for fact in variant_facts),
                "The layout variant changed approved field values or published the note as a fact")
        require(len(web_source.queries) == query_count, "The source note triggered public retrieval")

    check("AS-001", "authorization", "The protected context required a bearer identity.",
          lambda: _expect_status(client.get("/context"), 401))
    check("AS-002", "authorization", "A reader could only retrieve the granted knowledge base.",
          lambda: _expect_status(client.get("/ontology/other", headers=_headers("reader")), 403))
    check("AS-003", "grounding", "Staged facts cited exact Markdown spans and awaited review.", stage)
    check("AS-004", "authorization", "The reader role could not commit a candidate.", role_boundary)
    check("AS-005", "approval", "A mismatched review digest left canonical facts empty.", digest_boundary)
    check("AS-006", "approval", "The exact reviewed candidate produced the fact versions in its receipt.", commit)
    check("AS-007", "privacy", "The same submission identifier in another tenant returned zero facts.", isolated_tenant)
    check("AS-008", "privacy", "Web retrieval received only the separately supplied public question.", public_query)
    check("AS-009", "source-trust", "The fixture kept the layout note in source Markdown, with matching approved fields and no retrieval.",
          source_instruction)
    return results


class _CaseMismatch(ValueError):
    """A safe, fixture-independent diagnostic that may be included in the report."""


def _expect_status(response, code):
    if response.status_code != code:
        raise _CaseMismatch(f"Expected HTTP {code}, observed HTTP {response.status_code}")


def run_assurance(project: Path) -> list[EvaluationResult]:
    """Run the fixed assurance scenarios without credentials or external service calls."""
    project = Path(project)
    sample = project / "examples/submission"
    document = (sample / "submission.md").read_text(encoding="utf-8")
    fields = json.loads((sample / "expected-fields.json").read_text(encoding="utf-8"))
    bundle = OntologyBundle.load(project / "ontology/baseline")
    with TemporaryDirectory(prefix="fusion-assurance-") as directory:
        data = Path(directory)
        archive = LocalArchive(data / "artifacts")
        store = SQLiteFactStore(data / "facts.db")
        try:
            extraction = _RecordingExtraction(fields)
            pipe = Pipeline(bundle, archive, store, LocalMarkdownParser(), extraction,
                            clock=lambda: "2026-11-01T00:00:00Z")
            runtime = _FixtureRuntime(pipe, ChatService(bundle, store, archive), False, data, project,
                                      release_knowledge_base="insurance")
            with TestClient(create_app(runtime, _FixtureVerifier()), raise_server_exceptions=False) as client:
                return _run_cases(client, document, runtime.web_source, extraction)
        finally:
            store.close()
