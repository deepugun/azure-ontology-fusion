"""Graph CLI scope and role boundaries; injected services are not live-cloud tests."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from ontology_fusion import cli
from ontology_fusion.auth import demo_principal
from ontology_fusion.temporal import Scope

SCOPE_ARGUMENTS = ["--knowledge-base", "insurance", "--submission-id", "submission-001"]
TIMES = ["--valid-at", "2026-08-01T00:00:00Z", "--known-at", "2026-11-20T00:00:00Z"]


def boundary(monkeypatch, roles):
    principal = demo_principal().model_copy(update={"roles": frozenset(roles)})
    monkeypatch.setattr(cli, "verifier_from_env", lambda: SimpleNamespace(verify=lambda token: principal))
    monkeypatch.setenv("ENTRA_API_BEARER_TOKEN", "synthetic-test-token")
    projector = Mock()
    projector.rebuild.return_value = {"replayed": False}
    projector.snapshot.return_value = {"complete": True}
    projector.neighbors.return_value = {"complete_within_depth": True}
    runtime = SimpleNamespace(release_knowledge_base=None, pipeline=SimpleNamespace(), graph_projector=Mock(return_value=projector))
    monkeypatch.setattr(cli, "create_runtime", lambda *args, **kwargs: runtime)
    return runtime, projector, principal


@pytest.mark.parametrize("command", ["graph-rebuild", "graph-snapshot", "graph-neighbors"])
def test_graph_help_is_available(command, capsys):
    with pytest.raises(SystemExit) as result:
        cli.main([command, "--help"])
    assert result.value.code == 0
    assert "knowledge-base" in capsys.readouterr().out


def test_graph_rebuild_requires_operator_role_before_service(monkeypatch):
    runtime, projector, _ = boundary(monkeypatch, ["Knowledge.Read"])
    with pytest.raises(PermissionError):
        cli.main(["--live", "graph-rebuild", *SCOPE_ARGUMENTS])
    runtime.graph_projector.assert_not_called()
    projector.rebuild.assert_not_called()


def test_graph_snapshot_binds_verified_scope_and_both_times(monkeypatch, capsys):
    runtime, projector, principal = boundary(monkeypatch, ["Knowledge.Read"])
    assert cli.main(["--live", "graph-snapshot", *SCOPE_ARGUMENTS, *TIMES]) == 0
    scope = Scope(principal.tenant_id, "insurance", "submission-001")
    runtime.graph_projector.assert_called_once_with(scope)
    projector.snapshot.assert_called_once_with(
        scope, valid_at=TIMES[1], known_at=TIMES[3], subject=None, limit=500)
    assert '"complete": true' in capsys.readouterr().out


def test_graph_traversal_forwards_only_bounded_semantic_arguments(monkeypatch, capsys):
    runtime, projector, principal = boundary(monkeypatch, ["Knowledge.Read"])
    predicate = "https://example.org/insurance/HasCoverage"
    assert cli.main(["--live", "graph-neighbors", *SCOPE_ARGUMENTS, *TIMES,
                     "--start-iri", "urn:sample:policy", "--predicate", predicate,
                     "--max-depth", "1", "--max-nodes", "20", "--max-edges", "30"]) == 0
    scope = Scope(principal.tenant_id, "insurance", "submission-001")
    runtime.graph_projector.assert_called_once_with(scope)
    projector.neighbors.assert_called_once_with(
        scope, start_iri="urn:sample:policy", predicates=(predicate,),
        valid_at=TIMES[1], known_at=TIMES[3], max_depth=1, max_nodes=20, max_edges=30)
    assert "complete_within_depth" in capsys.readouterr().out


def test_graph_cli_refuses_implicit_local_database(monkeypatch):
    monkeypatch.setattr(cli, "create_runtime", lambda *a, **k: pytest.fail("Runtime must not open"))
    with pytest.raises(SystemExit) as result:
        cli.main(["graph-rebuild", *SCOPE_ARGUMENTS])
    assert result.value.code == 2

