"""Exercise chat over ASGI HTTP with one synthetic submission and deterministic local providers."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from .api import create_app
from .contracts import ChatAnswer
from .demo import run_demo
from .evaluation import EvaluationCase, EvaluationResult, evaluate
from .runtime import create_runtime
from .temporal import iso, utc

PREDICATE = "https://example.org/insurance/EachOccurrenceLimit"
QUESTION = "What is the each occurrence limit?"
AUGUST = "2026-08-01T00:00:00Z"
BEFORE = "2026-11-10T00:00:00Z"
AFTER = "2026-11-20T00:00:00Z"
ENDORSEMENT = "Endorsement E-01 increases the each occurrence limit to $3,000,000 USD effective 2026-07-01."


def _request(valid, known, **sources):
    return {"knowledge_base": "insurance", "submission_id": "submission-001", "question": QUESTION,
            "valid_at": valid, "known_at": known, **sources}


def _result(case, metric, ok, reason):
    return EvaluationResult(f"chat-{case}-{metric}", metric, bool(ok), reason)


def _answer(response):
    if response.status_code != 200:
        return None
    try:
        return ChatAnswer.model_validate(response.json())
    except ValueError:
        return None


def _score_answer(case, answer, markdown, expected, value, valid, known, ontology_sha256):
    """Use the original document and expected-field fixture as the relevance and grounding labels."""
    quotes = {name: field["quote"] for name, field in expected.items()}
    if value == "3000000":
        quotes["eachOccurrenceLimit"] = ENDORSEMENT
    docs = [c for c in answer.citations if c.source == "document"]
    matching = [c for c in docs if c.ontology_predicates == [PREDICATE] and c.title == "eachOccurrenceLimit"]
    cited_ids = set(re.findall(r"\[([^\[\]\n]+)\]", answer.text))
    returned_ids = {c.id for c in answer.citations}
    valid_spans = 0
    for citation in docs:
        span = re.fullmatch(r"markdown:char:(\d+)-(\d+)", citation.locator)
        if span and citation.title in quotes:
            start, end = map(int, span.groups())
            quote = quotes[citation.title]
            valid_spans += (0 <= start < end <= len(markdown) and markdown[start:end] == quote and quote in citation.text)
    correct_value = (len(matching) == 1 and f"Value: {value}." in matching[0].text
                     and f"[{matching[0].id}]" in answer.text)
    expected_names = set(quotes)
    retrieved_names = {c.title for c in docs}
    return [
        _result(case, "temporal-answer", correct_value and f"Value: {value}." in answer.text,
                f"expected eachOccurrenceLimit={value} at valid={valid} known={known}"),
        _result(case, "retrieval", len(matching) == 1 and expected_names == retrieved_names,
                f"{len(expected_names & retrieved_names)}/{len(expected_names)} fixture fields retrieved; "
                f"{len(matching)}/{len(docs)} document citations target the requested limit"),
        _result(case, "source-spans", bool(docs) and valid_spans == len(docs),
                f"{valid_spans}/{len(docs)} document citations match the original span and labeled quote"),
        _result(case, "citation-integrity", bool(cited_ids) and cited_ids == returned_ids
                and len(returned_ids) == len(answer.citations),
                f"{len(cited_ids & returned_ids)}/{len(cited_ids)} referenced IDs resolve in evidence-only answer"),
        _result(case, "time-and-release", answer.valid_at == iso(valid) and answer.known_at == iso(known)
                and answer.ontology_sha256 == ontology_sha256 and all(
                    c.recorded_at and utc(c.recorded_at) <= utc(known) for c in answer.citations),
                "returned clocks, release digest and evidence recording times match the query"),
    ]


class _EvidenceSelector:
    """Select the requested predicate's document evidence through the structured completion interface."""

    def __init__(self, *, unknown_reference=False):
        self.unknown_reference = unknown_reference

    def complete_json(self, messages, schema, name):
        if name != "grounded_chat":
            raise ValueError("unexpected completion task in chat evaluation")
        evidence = json.loads(messages[-1]["content"])["evidence"]
        hit = next(c for c in evidence if c["source"] == "document" and "each occurrence monetary limit" in c["text"])
        reference = "missing-fixture-reference" if self.unknown_reference else hit["id"]
        return {"sentences": [{"text": hit["text"], "citation_ids": [reference]}]}


@contextmanager
def evaluation_directory(project: Path):
    # This suite runs serially in the evaluation CLI. The caller's deployment configuration
    # is restored even when fixture seeding or an HTTP evaluation fails.
    fixture_env = {"FUSION_ONTOLOGY_DIR": str((project / "ontology/baseline").resolve()), "FUSION_RECOVERY_PASSES": "0"}
    with patch.dict(os.environ, fixture_env), TemporaryDirectory(prefix="fusion-api-evals-") as temp:
        yield Path(temp)


def run_chat_evals(project: Path) -> list[EvaluationResult]:
    """Score the local app's HTTP responses. Each run creates fresh fixture state."""
    sample = project / "examples/submission"
    markdown = (sample / "submission.md").read_text()
    expected = json.loads((sample / "expected-fields.json").read_text())
    snapshot = json.loads((sample / "fabric-snapshot.json").read_text())
    result = []
    with evaluation_directory(project) as output:
        report = run_demo(project, output)
        runtime = create_runtime(project, output)
        try:
            with TestClient(create_app(runtime), raise_server_exceptions=False) as client:
                for case, valid, known, limit in (
                    ("before-review", AUGUST, BEFORE, "2000000"),
                    ("after-review", AUGUST, AFTER, "3000000"),
                    ("before-effective", "2026-06-30T23:59:59Z", AFTER, "2000000"),
                    ("both-boundaries", "2026-07-01T00:00:00Z", "2026-11-15T00:00:00Z", "3000000"),
                ):
                    response = client.post("/chat", json=_request(valid, known))
                    answer = _answer(response)
                    if answer is None:
                        for metric in ("temporal-answer", "retrieval", "source-spans", "citation-integrity", "time-and-release"):
                            result.append(_result(case, metric, False, f"invalid chat response, HTTP {response.status_code}"))
                        continue
                    result.extend(_score_answer(case, answer, markdown, expected, limit, valid, known,
                                                report["ontology_sha256"]))

                response = client.post("/chat", json=_request(AUGUST, AFTER,
                    fabric_snapshot_keys=[report["fabric_snapshot_key"]], include_work_iq=True))
                answer = _answer(response)
                if answer is not None:
                    statuses = {s.source: s.status for s in answer.sources}
                    fabric = [c for c in answer.citations if c.source == "fabric" and c.ontology_predicates == [PREDICATE]
                              and c.locator == snapshot["source"] + "#row=0;column=each_occurrence_limit"]
                    staged = snapshot["rows"][0]["each_occurrence_limit"]
                    correct = (len(fabric) == 1 and f"each_occurrence_limit = {staged}." in fabric[0].text and
                               any(c.source == "document" and ENDORSEMENT in c.text for c in answer.citations))
                    result.append(_result("disagreement", "source-separation", correct and statuses.get("fabric") == "available",
                                          "Fabric's captured value and the approved endorsement have distinct citations"))
                    result.append(_result("unconfigured", "source-status", statuses.get("work_iq") == "not_configured"
                                          and not any(c.source == "work_iq" for c in answer.citations),
                                          "requested unconfigured Work IQ contributes no citations"))
                else:
                    result.append(_result("disagreement", "source-separation", False, f"invalid chat response, HTTP {response.status_code}"))
                    result.append(_result("unconfigured", "source-status", False, f"invalid chat response, HTTP {response.status_code}"))

                response = client.post("/chat", json=_request(AUGUST, "2026-10-01T00:00:00Z"))
                empty = _answer(response)
                result.append(_result("before-first-approval", "abstention", empty is not None and not empty.citations
                                      and "no accessible evidence" in empty.text.casefold(),
                                      "empty history returns an evidence-free abstention"))

                runtime.chat.model = _EvidenceSelector()
                synthesis_case = EvaluationCase("chat-synthesized-grounding", "synthesis", QUESTION,
                    "select the approved limit and cite its document evidence",
                    must_include=("Value: 3000000.", ENDORSEMENT), must_exclude=("Value: 2000000.",))

                def synthesized_text(prompt):
                    payload = _request(AUGUST, AFTER)
                    payload["question"] = prompt
                    response = client.post("/chat", json=payload)
                    response.raise_for_status()
                    answer = ChatAnswer.model_validate(response.json())
                    cited = re.findall(r"\[([^\[\]\n]+)\]", answer.text)
                    supporting = {c.id for c in answer.citations if c.source == "document"
                                  and c.ontology_predicates == [PREDICATE] and ENDORSEMENT in c.text}
                    if not cited or not set(cited) <= supporting:
                        raise ValueError("synthesis lacks matching supporting citation IDs")
                    return answer.text
                result.extend(evaluate(synthesized_text, [synthesis_case]))
                runtime.chat.model = _EvidenceSelector(unknown_reference=True)
                response = client.post("/chat", json=_request(AUGUST, AFTER))
                result.append(_result("unknown-reference", "synthesis", response.status_code == 422,
                                      f"completion with an unknown citation ID returned HTTP {response.status_code}"))
        finally:
            runtime.pipeline.store.close()
    return result
