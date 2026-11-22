"""Read-only graph HTTP routes bind verified identity and preserve projector semantics."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi.testclient import TestClient
import pytest

from ontology_fusion.api import create_app
from ontology_fusion.auth import demo_principal
from ontology_fusion.ontology import OntologyBundle
from ontology_fusion.postgres_graph import ProjectionIntegrityError, ProjectionLimitExceeded, ProjectionMissing, StaleProjection
from ontology_fusion.temporal import Scope

BASE = "/knowledge/insurance/submissions/submission-001/graph"
TIMES = {"valid_at": "2026-08-01T00:00:00Z", "known_at": "2026-11-20T00:00:00Z"}
RELATION = "https://example.org/insurance/HasCoverage"


@pytest.fixture
def graph_api():
    projector = Mock()
    runtime = SimpleNamespace(release_knowledge_base=None, local=False, postgres_connection_factory=Mock(), graph_projector=Mock(return_value=projector))
    verifier = Mock()
    verifier.verify.return_value = demo_principal()
    with TestClient(create_app(runtime, verifier), headers={"Authorization": "Bearer fixture"}) as client:
        yield client, runtime, projector


def test_snapshot_is_scoped_and_returns_provenance(graph_api):
    client, runtime, projector = graph_api
    projector.snapshot.return_value = {"generation_id": "g", "assertions": [{"evidence": [{"locator": "document"}]}]}
    response = client.get(f"{BASE}/snapshot", params={**TIMES, "limit": 10, "subject": "urn:fixture:policy"})
    assert response.status_code == 200
    assert response.json() == projector.snapshot.return_value
    scope = Scope(demo_principal().tenant_id, "insurance", "submission-001")
    runtime.graph_projector.assert_called_once_with(scope)
    projector.snapshot.assert_called_once_with(scope, **TIMES, limit=10, subject="urn:fixture:policy")


def test_neighbors_repeated_predicates_and_limits(graph_api):
    client, runtime, projector = graph_api
    projector.neighbors.return_value = {"complete_within_depth": True, "nodes": [], "edges": []}
    predicates = [RELATION, "https://example.org/insurance/HasInsured"]
    response = client.get(f"{BASE}/neighbors", params={**TIMES, "start_iri": "urn:fixture:policy",
                          "predicate": predicates, "max_depth": 1, "max_nodes": 40, "max_edges": 80})
    assert response.status_code == 200
    assert response.json() == projector.neighbors.return_value
    scope = Scope(demo_principal().tenant_id, "insurance", "submission-001")
    runtime.graph_projector.assert_called_once_with(scope)
    projector.neighbors.assert_called_once_with(scope, **TIMES, start_iri="urn:fixture:policy",
                                                predicates=predicates, max_depth=1, max_nodes=40, max_edges=80)


@pytest.mark.parametrize("path,headers,status", [
    (BASE, {"Authorization": ""}, 401),
    (BASE.replace("/insurance/", "/unauthorized/"), {}, 403),
])
def test_authorization_precedes_graph_access(graph_api, path, headers, status):
    client, runtime, _ = graph_api
    assert client.get(f"{path}/snapshot", params=TIMES, headers=headers).status_code == status
    runtime.graph_projector.assert_not_called()


def test_graph_requires_reader_role():
    projector = Mock()
    runtime = SimpleNamespace(release_knowledge_base=None, local=False, graph_projector=projector)
    verifier = Mock()
    verifier.verify.return_value = demo_principal().model_copy(update={"roles": frozenset({"Knowledge.Ingest"})})
    with TestClient(create_app(runtime, verifier)) as client:
        response = client.get(f"{BASE}/snapshot", params=TIMES, headers={"Authorization": "Bearer fixture"})
    assert response.status_code == 403
    projector.assert_not_called()


@pytest.mark.parametrize("enabled", [True, False])
def test_graph_capability_reflects_configured_factory(graph_api, enabled):
    client, runtime, _ = graph_api
    runtime.postgres_connection_factory = Mock() if enabled else None
    runtime.pipeline = Mock()
    runtime.pipeline.bundle = OntologyBundle.load(Path(__file__).resolve().parents[1] / "ontology/baseline")
    assert client.get("/context").json()["postgres_graph"] is enabled


def test_local_replay_reports_unavailable(graph_api):
    client, runtime, _ = graph_api
    runtime.local = True
    runtime.postgres_connection_factory = None
    assert client.get(f"{BASE}/snapshot", params=TIMES).status_code == 503
    runtime.graph_projector.assert_not_called()


def test_local_rehearsal_can_read_configured_graph(graph_api):
    client, runtime, projector = graph_api
    runtime.local = True
    projector.snapshot.return_value = {"complete": True}
    assert client.get(f"{BASE}/snapshot", params=TIMES).json() == {"complete": True}


@pytest.mark.parametrize("suffix,params", [
    ("snapshot", {"valid_at": TIMES["valid_at"]}),
    ("snapshot", {**TIMES, "allow_stale": True}),
    ("snapshot", {**TIMES, "tenant_id": "untrusted"}),
    ("snapshot", {**TIMES, "limit": 5001}),
    ("neighbors", {**TIMES, "start_iri": "urn:fixture:policy"}),
    ("neighbors", {**TIMES, "start_iri": "urn:fixture:policy", "predicate": RELATION, "max_depth": 4}),
])
def test_invalid_queries_do_not_read_data(graph_api, suffix, params):
    client, _, projector = graph_api
    assert client.get(f"{BASE}/{suffix}", params=params).status_code == 422
    assert not projector.method_calls


@pytest.mark.parametrize("error,status", [(ProjectionMissing(), 404), (StaleProjection(), 409),
                                          (ProjectionLimitExceeded("Traversal exceeds node budget"), 422),
                                          (ProjectionIntegrityError("internal data"), 503)])
def test_projection_failures_have_distinct_responses(graph_api, error, status):
    client, _, projector = graph_api
    projector.snapshot.side_effect = error
    response = client.get(f"{BASE}/snapshot", params=TIMES)
    assert response.status_code == status
    assert "internal data" not in response.text
