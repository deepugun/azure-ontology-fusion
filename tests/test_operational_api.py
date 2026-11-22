"""Authenticate operational HTTP reads and writes against the single-submission fixture."""
import json
from pathlib import Path
from unittest.mock import Mock

from fastapi.testclient import TestClient
import pytest

from ontology_fusion import operational_api
from ontology_fusion.api import create_app
from ontology_fusion.auth import demo_principal
from ontology_fusion.contracts import ReviewRecord
from ontology_fusion.runtime import create_runtime
from ontology_fusion.temporal import Scope


ROOT = Path(__file__).resolve().parents[1]
BASE = "/knowledge/insurance/submissions/submission-001"
SCOPE = Scope("demo-tenant", "insurance", "submission-001")
VALID = "2026-08-01T00:00:00Z"
KNOWN = "2026-11-20T00:00:00Z"


@pytest.fixture
def api(tmp_path):
    runtime = create_runtime(ROOT, tmp_path)
    runtime.local = False
    runtime.release_knowledge_base = "insurance"
    runtime.pipeline.clock = lambda: KNOWN
    verifier = Mock()
    verifier.verify.return_value = demo_principal()
    try:
        with TestClient(create_app(runtime, verifier), headers={"Authorization": "Bearer synthetic"}) as client:
            yield client, runtime, verifier
    finally:
        runtime.pipeline.store.close()


def approve_document(pipe):
    principal = demo_principal()
    candidate = pipe.stage(principal, "insurance", "submission-001", "policy",
                           (ROOT / "examples/submission/submission.md").read_bytes(), "text/markdown")
    pipe.approve(principal, "insurance", "submission-001", candidate["run_id"],
                 ReviewRecord(candidate_sha256=candidate["candidate_sha256"], decision="approve",
                              rationale="Synthetic review of policy identity and document evidence."))


def test_canonical_facts_depend_on_both_clocks_and_scope(api):
    client, rt, _ = api
    approve_document(rt.pipeline)
    params = {"valid_at": VALID, "known_at": KNOWN}
    response = client.get(BASE + "/facts", params=params)
    assert response.status_code == 200
    result = response.json()
    assert result["ontology"]["sha256"] == rt.pipeline.bundle.sha256
    assert all(f["scope"]["tenant_id"] == SCOPE.tenant_id and f["evidence"] for f in result["facts"])
    assert any(f["value"] == {"value": "GL-2026-001", "datatype": "http://www.w3.org/2001/XMLSchema#string"}
               for f in result["facts"])
    for alternate in ({"known_at": "2026-10-01T00:00:00Z"}, {"valid_at": "2028-01-01T00:00:00Z"}):
        assert client.get(BASE + "/facts", params=params | alternate).json()["facts"] == []
    assert client.get(BASE.replace("submission-001", "other") + "/facts", params=params).json()["facts"] == []
    assert client.get(BASE + "/facts", params={"known_at": KNOWN}).status_code == 422
    assert client.get(BASE + "/facts", params=params | {"tenant_id": "other"}).status_code == 422


def test_export_publishes_scoped_artifacts_and_replays(api):
    client, rt, _ = api
    approve_document(rt.pipeline)
    path = BASE + "/graph/export"
    body = {"valid_at": VALID, "known_at": KNOWN}
    response = client.post(path, json=body)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["fact_versions"] > 0 and result["snapshot_triples"] > 0
    for key in ("history_key", "snapshot_key"):
        assert result[key].startswith("tenants/demo-tenant/knowledge/insurance/submissions/submission-001/graph/")
        assert rt.pipeline.archive.read(result[key])
    assert client.post(path, json=body).json() == result
    assert client.post(path, json=body | {"destination": "other"}).status_code == 422


def test_graph_rebuild_uses_only_verified_scope(api, monkeypatch):
    client, rt, verifier = api
    projector = Mock()
    projector.rebuild.return_value = {"generation_id": "generation", "replayed": True}
    factory = Mock(return_value=projector)
    monkeypatch.setattr(rt, "graph_projector", factory)
    assert client.post(BASE + "/graph/rebuild").status_code == 503
    rt.postgres_connection_factory = Mock()
    verifier.verify.return_value = demo_principal().model_copy(update={"roles": frozenset({"Knowledge.Read"})})
    assert client.post(BASE + "/graph/rebuild").status_code == 403
    factory.assert_not_called()
    verifier.verify.return_value = demo_principal()
    assert client.post(BASE + "/graph/rebuild").json() == projector.rebuild.return_value
    factory.assert_called_once_with(SCOPE)
    projector.rebuild.assert_called_once_with(SCOPE)


@pytest.fixture
def source(monkeypatch):
    monkeypatch.setenv("FABRIC_SQL_SERVER", "sample.datawarehouse.fabric.microsoft.com")
    monkeypatch.setenv("FABRIC_SQL_DATABASE", "PolicySource")
    snapshot = json.loads((ROOT / "examples/submission/fabric-snapshot.json").read_text())
    reader = Mock()
    reader.read_snapshot.return_value = snapshot
    constructor = Mock(return_value=reader)
    monkeypatch.setattr(operational_api, "FabricSQLReader", constructor)
    monkeypatch.setattr(operational_api, "azure_credential", Mock())
    return constructor, reader


def test_fabric_read_requires_approved_identity_and_stages_for_review(api, source):
    client, rt, _ = api
    constructor, reader = source
    body = {"policy_number": "GL-2026-001", "valid_at": VALID}
    assert client.post(BASE + "/fabric/read", json=body).status_code == 409
    approve_document(rt.pipeline)
    assert client.post(BASE.replace("submission-001", "other") + "/fabric/read", json=body).status_code == 409
    assert client.post(BASE + "/fabric/read", json=body | {"policy_number": "another-policy"}).status_code == 409
    assert client.post(BASE + "/fabric/read", json=body | {"valid_at": "2028-01-01T00:00:00Z"}).status_code == 409
    assert client.post(BASE + "/fabric/read", json=body | {"valid_at": "not-a-time"}).status_code == 422
    assert client.post(BASE + "/fabric/read", json=body | {"sql": "ignored"}).status_code == 422
    assert client.post(BASE + "/fabric/read", json=body | {"bindings": {}}).status_code == 422
    constructor.assert_not_called()
    operational_api.azure_credential.assert_not_called()
    before = rt.pipeline.store.history(SCOPE)
    response = client.post(BASE + "/fabric/read", json=body)
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "review_required"
    operational_api.azure_credential.assert_called_once_with()
    operational_api.azure_credential.return_value.close.assert_called_once_with()
    reader.read_snapshot.assert_called_once_with("demo-tenant", "GL-2026-001", knowledge_base="insurance",
                                                submission_id="submission-001")
    assert rt.pipeline.store.history(SCOPE) == before


def test_fabric_read_refuses_unconfigured_or_mismatched_mapping(api, source, tmp_path, monkeypatch):
    client, rt, verifier = api
    body = {"policy_number": "GL-2026-001", "valid_at": VALID}
    verifier.verify.return_value = demo_principal().model_copy(update={"roles": frozenset({"Knowledge.Read"})})
    assert client.post(BASE + "/fabric/read", json=body).status_code == 403
    verifier.verify.return_value = demo_principal()
    mapping = json.loads((ROOT / "ontology/baseline/fabric-bindings.json").read_text())
    mapping["source_view"] = "dbo.unreviewed"
    dest = tmp_path / "wrong.json"
    dest.write_text(json.dumps(mapping))
    monkeypatch.setenv("FUSION_FABRIC_BINDINGS_FILE", str(dest))
    assert client.post(BASE + "/fabric/read", json=body).status_code == 503
    rt.local = True
    assert client.post(BASE + "/fabric/read", json=body).status_code == 503
    source[0].assert_not_called()
    operational_api.azure_credential.assert_not_called()
