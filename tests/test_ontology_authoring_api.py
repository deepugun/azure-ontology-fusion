"""Exercise the JSON authoring API and pass complete responses into the next stage."""
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from ontology_fusion.api import create_app
from ontology_fusion.archive import read_json
from ontology_fusion.auth import demo_principal
from ontology_fusion.ontology_release_api import draft_key
from ontology_fusion.runtime import create_runtime


ROOT = Path(__file__).resolve().parents[1]
PREFIX = "/ontology/insurance"
TABLE = {"csv": "region,limit\nNortheast,2000000\n", "namespace": "https://example.org/table/", "class_name": "Assessment"}


@pytest.fixture
def api(tmp_path):
    runtime = create_runtime(ROOT, tmp_path)
    with TestClient(create_app(runtime)) as client:
        yield client, runtime
    runtime.pipeline.store.close()


def test_table_generate_and_validate_existing_ontology(api):
    client, runtime = api
    table = client.post(PREFIX + "/discover-table", json=TABLE)
    assert table.status_code == 200
    assert "Northeast" not in table.text
    assert table.json()["columns"]["row_count"] == 1
    body = {"discovery": table.json()}
    result = client.post(PREFIX + "/generate", json=body)
    assert result.status_code == 200
    draft = result.json()
    assert draft["generation"]["discovery_format"] == "csv_schema"
    assert draft["generation"]["column_evidence"] == table.json()["columns"]
    assert draft["profile"] == runtime.pipeline.bundle.profile.model_dump()
    assert draft["draft_sha256"] == client.post(PREFIX + "/generate", json=body).json()["draft_sha256"]
    record = read_json(runtime.pipeline.archive, draft_key("demo-tenant", "insurance", draft["draft_sha256"]))
    assert record["generation"] == draft["generation"]
    validation = client.post(PREFIX + "/validate", json={key: draft[key] for key in ("ontology_ttl", "profile")})
    assert validation.status_code == 200
    contracts = validation.json()
    assert contracts["candidate_sha256"] == draft["generation"]["candidate_sha256"]
    assert contracts["extraction_schema"]["properties"] and contracts["shapes_ttl"] and contracts["quality"]

    # Carry the server's exact draft into approval without access to its filesystem.
    reference = {"draft_sha256": draft["draft_sha256"]}
    review = client.post(PREFIX + "/review-change", json=reference)
    assert review.status_code == 200, review.text
    reference["change_review_sha256"] = review.json()["change_review_sha256"]
    verified = client.post(PREFIX + "/verify-change", json=reference)
    assert verified.status_code == 200 and verified.json()["verified"]
    decision = {"candidate_sha256": contracts["candidate_sha256"], "change_review_sha256": reference["change_review_sha256"],
                "decision": "approve", "rationale": "Reviewed the table additions against the serving vocabulary."}
    release = client.post(PREFIX + "/release", json={"draft_sha256": draft["draft_sha256"], "approval": decision})
    assert release.status_code == 201, release.text
    retrieved = client.get(PREFIX + "/releases/" + contracts["candidate_sha256"])
    assert retrieved.json() == release.json()
    assert client.get(PREFIX + "/bundle").json()["sha256"] == review.json()["base_sha256"]


def test_discovery_grounds_model_proposals_and_feeds_generation(api):
    class Model:
        def complete_json(self, messages, schema, name):
            assert name == "ontology_proposals"
            quote = "Adjustment"
            start = messages[-1]["content"].index(quote)
            return {"concepts": [{"iri": "https://example.org/insurance/Adjustment", "kind": "Class",
                    "label": quote, "definition": "An adjustment to a submission.",
                    "domain": None, "range": None, "quote": quote, "start": start, "end": start + len(quote)}]}

    client, runtime = api
    request = {"sources": [{"source_id": "doc1", "markdown": "An Adjustment changes a submission."}]}
    assert client.post(PREFIX + "/discover", json=request).status_code == 503
    runtime.pipeline.model = Model()
    discovered = client.post(PREFIX + "/discover", json=request)
    assert discovered.status_code == 200
    assert discovered.json()["proposals"][0]["evidence"][0]["quote"] == "Adjustment"
    generated = client.post(PREFIX + "/generate", json={"discovery": discovered.json()})
    assert generated.status_code == 200 and generated.json()["generation"]["discovery_format"] == "corpus"
    assert client.post(PREFIX + "/generate", json={"discovery": discovered.json(), "include_active_base": False}).status_code == 422


def test_conflicted_reconciliation_survives_generation(api):
    client, _ = api
    ex = "<https://example.org/C>"
    predicate = "<http://www.w3.org/2000/01/rdf-schema#comment>"
    response = client.post(PREFIX + "/reconcile", json={
        "corpus_ttl": f'{ex} {predicate} "Meaning one" .', "fabric_ttl": f'{ex} {predicate} "Meaning two" .'})
    assert response.status_code == 200
    draft = client.post(PREFIX + "/generate", json={"discovery": response.json()}).json()
    assert draft["generation"]["status"] == "conflicts_require_review"
    assert draft["profile"] is None
    assert draft["generation"]["conflicts"] == response.json()["conflicts"]


def test_rejects_paths_invalid_table_evidence_and_oversize_markdown(api):
    client, _ = api
    assert client.post(PREFIX + "/discover-table", json=TABLE | {"path": "anything.csv"}).status_code == 422
    result = client.post(PREFIX + "/discover-table", json=TABLE).json()
    result["columns"]["row_count"] = 100
    assert client.post(PREFIX + "/generate", json={"discovery": result}).status_code == 422
    assert client.post(PREFIX + "/generate", json={"discovery": {"unknown": True}}).status_code == 422
    assert client.post(PREFIX + "/generate", json={"discovery": "not Turtle"}).status_code == 422
    assert client.post(PREFIX + "/reconcile", json={"corpus_ttl": "invalid", "fabric_ttl": ""}).status_code == 422
    oversized = {"sources": [{"source_id": "doc1", "markdown": "x" * 100_001}]}
    assert client.post(PREFIX + "/discover", json=oversized).status_code == 422


@pytest.mark.parametrize(("roles", "knowledge_bases"), [
    ({"Knowledge.Read"}, {"insurance"}), ({"Ontology.Steward"}, {"unrelated"}),
])
def test_authoring_roles_and_scope(api, roles, knowledge_bases):
    _, runtime = api
    runtime.local = False
    principal = demo_principal().model_copy(update={"roles": roles, "knowledge_bases": knowledge_bases})
    verifier = SimpleNamespace(verify=lambda _: principal)
    headers = {"Authorization": "Bearer fixture"}
    with TestClient(create_app(runtime, verifier=verifier)) as client:
        assert client.post(PREFIX + "/discover-table", json=TABLE).status_code == 401
        for route, body in [
            ("discover", {"sources": [{"source_id": "doc1", "markdown": "secret"}]}),
            ("discover-table", TABLE), ("reconcile", {"corpus_ttl": "", "fabric_ttl": ""}),
            ("generate", {"discovery": ""}),
            ("validate", {"ontology_ttl": "", "profile": runtime.pipeline.bundle.profile.model_dump()}),
        ]:
            assert client.post(f"{PREFIX}/{route}", headers=headers, json=body).status_code == 403


def test_malformed_provider_result_is_reported_as_upstream_failure(api):
    client, runtime = api
    runtime.pipeline.model = SimpleNamespace(complete_json=lambda **kw: {"private-provider-field": "private"})
    response = client.post(PREFIX + "/discover", json={"sources": [{"source_id": "d", "markdown": "text"}]})
    assert response.status_code == 502
    assert "private" not in response.text


def test_reconciliation_checks_the_combined_graph_budget(api, monkeypatch):
    from ontology_fusion import rdf_limits

    client, _ = api
    monkeypatch.setattr(rdf_limits, "MAX_TRIPLES", 3)
    left = '<urn:example:a> <urn:example:p> "1", "2" .'
    right = '<urn:example:b> <urn:example:p> "3", "4" .'
    assert client.post(PREFIX + "/reconcile", json={"corpus_ttl": left, "fabric_ttl": ""}).status_code == 200
    assert client.post(PREFIX + "/reconcile", json={"corpus_ttl": left, "fabric_ttl": right}).status_code == 422


def test_authoring_bounds_blank_node_symmetry_before_canonicalizing(api, monkeypatch):
    from ontology_fusion import rdf_limits

    client, runtime = api
    monkeypatch.setattr(rdf_limits, "MAX_MATCHES", 30)
    pattern = '[] <urn:example:p> "same" .\n'
    # Each two-node graph fits. Four indistinguishable nodes in the union exceed the budget.
    assert client.post(PREFIX + "/reconcile", json={"corpus_ttl": pattern * 2, "fabric_ttl": ""}).status_code == 200
    assert client.post(PREFIX + "/reconcile", json={"corpus_ttl": pattern * 2, "fabric_ttl": pattern * 2}).status_code == 422
    assert client.post(PREFIX + "/generate", json={"discovery": pattern * 4}).status_code == 422
    active = runtime.pipeline.bundle
    invalid = {"ontology_ttl": active.ttl + pattern * 4, "profile": active.profile.model_dump()}
    assert client.post(PREFIX + "/validate", json=invalid).status_code == 422


def test_authoring_parser_bounds_duplicate_statements(api, monkeypatch):
    from ontology_fusion import rdf_limits

    client, _ = api
    monkeypatch.setattr(rdf_limits, "MAX_TRIPLES", 3)
    repeated = '<urn:example:a> <urn:example:p> "1" .\n'
    assert client.post(PREFIX + "/reconcile", json={"corpus_ttl": repeated * 4, "fabric_ttl": ""}).status_code == 422
