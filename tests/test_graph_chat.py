import asyncio
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from ontology_fusion.auth import demo_principal
from ontology_fusion.contracts import ChatRequest
from ontology_fusion.postgres_graph import ProjectionLimitExceeded, ProjectionMissing, StaleProjection
from ontology_fusion.runtime import create_runtime
from ontology_fusion.temporal import Scope

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def chat(tmp_path):
    runtime = create_runtime(ROOT, tmp_path)
    yield runtime.chat
    runtime.pipeline.store.close()


@pytest.fixture
def neighborhood():
    return json.loads((ROOT / "examples/generated/postgres-graph/neighborhood.json").read_text())


def request(neighborhood, **overrides):
    fields = dict(knowledge_base="insurance", submission_id="submission-001",
                  question="Which coverage and insured parties are linked to this policy?",
                  valid_at=neighborhood["valid_at"], known_at=neighborhood["known_at"],
                  graph_query={"start_iri": neighborhood["start_iri"], "predicates": neighborhood["predicates"]})
    return ChatRequest(**(fields | overrides))


def graph_status(answer):
    return next(s for s in answer.sources if s.source == "postgres_graph")


def test_graph_uses_caller_scope_strict_clocks_and_canonical_citations(chat, neighborhood):
    principal = demo_principal()
    scope = Scope(principal.tenant_id, "insurance", "submission-001")
    factory = chat.graph_projector_factory = Mock()
    factory.return_value.neighbors.return_value = neighborhood
    query = request(neighborhood)
    answer = asyncio.run(chat.answer(principal, query))
    factory.assert_called_once_with(scope)
    factory.return_value.neighbors.assert_called_once_with(scope, valid_at=query.valid_at, known_at=query.known_at,
        start_iri=neighborhood["start_iri"], predicates=neighborhood["predicates"], max_depth=1,
        max_nodes=51, max_edges=50, allow_stale=False)
    assert graph_status(answer).status == "available"
    assert neighborhood["generation_id"] in graph_status(answer).detail
    for edge in neighborhood["edges"]:
        citation = next(c for c in answer.citations if c.id == "graph-" + edge["version_id"])
        assert citation.source == "postgres_graph" and not citation.external_live
        assert citation.locator == edge["assertion_id"]
        assert citation.ontology_predicates == [edge["predicate_iri"]]
        assert json.loads(citation.text)["evidence"] == edge["evidence"]


def test_graph_opt_in_and_unconfigured_local_status(chat, neighborhood):
    principal = demo_principal()
    factory = chat.graph_projector_factory = Mock()
    answer = asyncio.run(chat.answer(principal, request(neighborhood, graph_query=None)))
    factory.assert_not_called()
    assert all(s.source != "postgres_graph" for s in answer.sources)
    chat.graph_projector_factory = None
    assert graph_status(asyncio.run(chat.answer(principal, request(neighborhood)))).status == "not_configured"


def test_graph_cannot_change_scope_or_request_stale_results(chat, neighborhood):
    factory = chat.graph_projector_factory = Mock()
    with pytest.raises(PermissionError):
        asyncio.run(chat.answer(demo_principal(), request(neighborhood, knowledge_base="another-kb")))
    factory.assert_not_called()
    for extra in [{"tenant_id": "another"}, {"allow_stale": True}, {"max_depth": 4}, {"predicates": []}]:
        with pytest.raises(ValidationError):
            request(neighborhood, graph_query={"start_iri": neighborhood["start_iri"],
                                               "predicates": neighborhood["predicates"], **extra})


@pytest.mark.parametrize(("error", "detail"), [
    (StaleProjection(), "stale"), (ProjectionMissing(), "no active"),
    (ProjectionLimitExceeded(), "budget"), (RuntimeError("private-dsn"), "failed")])
def test_graph_failures_suppress_relation_evidence_and_secrets(chat, neighborhood, error, detail):
    factory = chat.graph_projector_factory = Mock()
    factory.return_value.neighbors.side_effect = error
    answer = asyncio.run(chat.answer(demo_principal(), request(neighborhood)))
    assert graph_status(answer).status == "failed"
    assert detail in graph_status(answer).detail
    assert "private-dsn" not in answer.model_dump_json()
    assert not any(c.source == "postgres_graph" for c in answer.citations)


def test_over_budget_graph_evidence_excludes_all_edges(chat, neighborhood):
    from ontology_fusion.chat import CHAT_GRAPH_TEXT_BUDGET
    neighborhood["edges"][-1]["evidence"][0]["quote"] = "X" * CHAT_GRAPH_TEXT_BUDGET
    factory = chat.graph_projector_factory = Mock()
    factory.return_value.neighbors.return_value = neighborhood
    answer = asyncio.run(chat.answer(demo_principal(), request(neighborhood)))
    assert graph_status(answer).status == "failed"
    assert not any(c.source == "postgres_graph" for c in answer.citations)
