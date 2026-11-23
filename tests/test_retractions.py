"""Reviewed withdrawals of one exact fact, exercised against both canonical backends."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from dataclasses import asdict
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi.testclient import TestClient
import pytest
from rdflib import Graph

from ontology_fusion.api import create_app
from ontology_fusion.auth import demo_principal
from ontology_fusion.contracts import ReviewRecord, digest
from ontology_fusion.graph import FUSION
from ontology_fusion.postgres_graph import StaleProjection
from ontology_fusion.runtime import create_runtime
from ontology_fusion.temporal import FactInput, PostgreSQLFactStore, Scope, iso
from ontology_fusion.worker import GraphProjector, OutboxDispatcher, validate_event
from scripts.demo_postgres_graph import isolated_schema


ROOT = Path(__file__).resolve().parents[1]
BASE = "/knowledge/insurance/submissions/submission-001"
SCOPE = Scope("demo-tenant", "insurance", "submission-001")
PREFIX = "https://example.org/insurance/"
OLD = "2026-11-01T00:00:00Z"
NOW = "2026-11-18T00:00:00Z"
LATER = "2026-11-20T00:00:00Z"
AUG = "2026-08-01T00:00:00Z"
JUL = "2026-07-01T00:00:00Z"
SEP = "2026-09-01T00:00:00Z"
WHY = "The reviewed policy endorsement withdraws this specific coverage assertion."
REVIEW = "Verified the cited canonical version and effective interval."


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
def api(request, tmp_path):
    runtime = create_runtime(ROOT, tmp_path)
    local = runtime.pipeline.store
    schema = nullcontext(None)
    if request.param == "postgres":
        dsn = os.getenv("FUSION_TEST_POSTGRES_DSN")
        if not dsn:
            pytest.skip("Set FUSION_TEST_POSTGRES_DSN for the disposable PostgreSQL test")
        schema = isolated_schema(dsn)
    try:
        with schema as pg:
            if pg:
                runtime.pipeline.store = PostgreSQLFactStore(pg.connect)
                runtime.postgres_connection_factory = pg.connect
            runtime.local = False
            runtime.release_knowledge_base = "insurance"
            verifier = Mock()
            verifier.verify.return_value = demo_principal()
            pipe = runtime.pipeline
            pipe.clock = lambda: OLD
            candidate = pipe.stage(demo_principal(), "insurance", "submission-001", "policy",
                                   (ROOT / "examples/submission/submission.md").read_bytes(), "text/markdown")
            pipe.approve(demo_principal(), "insurance", "submission-001", candidate["run_id"],
                         ReviewRecord(candidate_sha256=candidate["candidate_sha256"], decision="approve", rationale=REVIEW))
            versions = {f.slot.predicate.split("/")[-1]: f for f in pipe.store.history(SCOPE)}
            pipe.clock = lambda: NOW
            with TestClient(create_app(runtime, verifier), headers={"Authorization": "Bearer synthetic"}) as client:
                yield client, runtime, verifier, versions
    finally:
        local.close()


def propose(client, fact, **extra):
    response = client.post(BASE + "/retractions", json={"version_id": fact.version_id, "reason": WHY, **extra})
    assert response.status_code == 202, response.text
    return response.json()


def review(client, proposal, decision="approve", rationale=REVIEW):
    digest = proposal["proposal_sha256"]
    return client.post(f"{BASE}/retractions/{digest}/review",
                       json={"candidate_sha256": digest, "decision": decision, "rationale": rationale})


def facts_at(client, fact, valid, known):
    response = client.get(BASE + "/facts", params={"valid_at": valid, "known_at": known})
    assert response.status_code == 200, response.text
    return [r for r in response.json()["facts"] if r["slot"]["predicate"] == fact.slot.predicate]


def test_middle_withdrawal_is_reviewed_atomic_and_preserves_prior_knowledge(api):
    client, runtime, verifier, versions = api
    store = runtime.pipeline.store
    fact = versions["EachOccurrenceLimit"]
    initial_pending = len(store.pending_outbox(SCOPE))
    proposal = propose(client, fact, valid_from=JUL, valid_to=SEP)
    assert proposal == propose(client, fact, valid_from=JUL, valid_to=SEP)
    sha = proposal["proposal_sha256"]
    assert client.get(f"{BASE}/retractions/{sha}").json()["decision"] is None
    assert facts_at(client, fact, AUG, LATER)[0]["version_id"] == fact.version_id
    wrong = client.post(f"{BASE}/retractions/{sha}/review", json={"candidate_sha256": "a"*64,
                        "decision": "approve", "rationale": REVIEW})
    assert wrong.status_code == 409
    verifier.verify.return_value = demo_principal().model_copy(update={"subject_id": "reviewer"})
    accepted = review(client, proposal)
    assert accepted.status_code == 200, accepted.text
    receipt = accepted.json()
    assert receipt["status"] == "retracted" and receipt["revision"] == fact.revision + 1
    assert receipt["reviewer"] == "reviewer" and receipt["rationale"] == REVIEW and receipt["recorded_at"] == iso(NOW)
    assert len(receipt["retained_version_ids"]) == 2
    state = client.get(f"{BASE}/retractions/{sha}").json()
    assert state["proposal"] == proposal and state["decision"] == receipt
    assert digest(state["target_fact"]) == proposal["target"]["version_sha256"]
    runtime.pipeline.clock = lambda: LATER
    assert review(client, proposal).json() == receipt
    assert review(client, proposal, rationale=REVIEW + " Changed").status_code == 409
    assert not facts_at(client, fact, JUL, NOW) and not facts_at(client, fact, AUG, LATER)
    previous, = facts_at(client, fact, AUG, OLD)
    assert previous["version_id"] == fact.version_id and previous["recorded_to"] is None
    for valid in ("2026-06-01T00:00:00Z", SEP):
        survivor, = facts_at(client, fact, valid, LATER)
        assert survivor["derived_from"] == fact.version_id and survivor["version_id"] in receipt["retained_version_ids"]
        assert survivor["value"] == fact.value and survivor["evidence"] == [asdict(e) for e in fact.evidence]
    pending = store.pending_outbox(SCOPE)
    assert len(pending) == initial_pending + 1
    event, = [e for e in pending if e["payload"]["type"] == "FactRetracted"]
    assert event["event_id"] == receipt["event_id"] and event["payload"]["closed_version_ids"] == [fact.version_id]
    assert event["payload"]["created_version_ids"] == receipt["retained_version_ids"]
    assert WHY not in json.dumps(event) and REVIEW not in json.dumps(event) and "reviewer" not in json.dumps(event)


def test_entire_relationship_withdrawal_is_absent_from_rebuilt_graph(api):
    client, runtime, _, versions = api
    store = runtime.pipeline.store
    fact = versions["HasCoverage"]
    projector = runtime.graph_projector(SCOPE) if runtime.postgres_connection_factory else None
    if projector:
        projector.rebuild(SCOPE)
    proposal = propose(client, fact)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [f.result(timeout=10) for f in [pool.submit(review, client, proposal), pool.submit(review, client, proposal)]]
    assert all(r.status_code == 200 for r in results) and results[0].json() == results[1].json()
    receipt = results[0].json()
    assert receipt["retained_version_ids"] == []
    assert not facts_at(client, fact, AUG, NOW) and len(facts_at(client, fact, AUG, OLD)) == 1
    before = {"valid_at": AUG, "known_at": OLD}
    historical_rdf = client.get(BASE + "/graph", params=before)
    assert historical_rdf.status_code == 200
    assert not list(Graph().parse(data=historical_rdf.text, format="turtle").triples((None, FUSION.recordedTo, None)))
    exported = client.post(BASE + "/graph/export", json=before)
    assert exported.status_code == 200
    snapshot = runtime.pipeline.archive.read(exported.json()["snapshot_key"])
    assert not list(Graph().parse(data=snapshot, format="turtle").triples((None, FUSION.recordedTo, None)))
    if projector:
        def neighbors(known):
            return projector.neighbors(SCOPE, start_iri=fact.slot.subject, predicates=[fact.slot.predicate],
                                       valid_at=AUG, known_at=known)
        with pytest.raises(StaleProjection):
            neighbors(NOW)
        projector.rebuild(SCOPE)
        assert neighbors(OLD)["edges"][0]["recorded_to"] is None and not neighbors(NOW)["edges"]
        historical = client.get(BASE + "/graph/snapshot", params=before).json()
        edge, = [row for row in historical["assertions"] if row["version_id"] == fact.version_id]
        assert edge["recorded_to"] is None
        traversal = client.get(BASE + "/graph/neighbors", params={**before, "start_iri": fact.slot.subject,
                               "predicate": fact.slot.predicate}).json()
        assert traversal["edges"][0]["recorded_to"] is None
        assert not [r for r in projector.snapshot(SCOPE, valid_at=AUG, known_at=NOW)["assertions"]
                    if r["predicate_iri"] == fact.slot.predicate]
    rdf = GraphProjector(store, runtime.pipeline.archive).rebuild(SCOPE)
    manifest = json.loads(runtime.pipeline.archive.read(rdf["manifest"]["key"]))
    assert manifest["slot_revisions"][fact.slot.key] == receipt["revision"]
    assert manifest["max_recorded_at"] == iso(NOW)
    sender = Mock()
    OutboxDispatcher(store, sender, message_factory=lambda body, **kw: SimpleNamespace(body=body, **kw)).dispatch(SCOPE)
    message, = [c.args[0] for c in sender.send_messages.call_args_list if c.args[0].subject.endswith("fact-retracted.v1")]
    assert validate_event(message.body.encode(), message.message_id, lambda s: s == SCOPE)[1]["type"] == "FactRetracted"


def test_rejection_stale_slot_range_and_release_never_mutate_facts(api):
    client, runtime, _, versions = api
    fact = versions["EachOccurrenceLimit"]
    store = runtime.pipeline.store
    for bounds in ({"valid_to": "2025-05-01T00:00:00Z"}, {"valid_from": SEP, "valid_to": JUL}):
        assert client.post(BASE + "/retractions", json={"version_id": fact.version_id, "reason": WHY, **bounds}).status_code == 422
    rejected = propose(client, fact)
    assert review(client, rejected, "reject").json()["status"] == "rejected"
    assert review(client, rejected).status_code == 409
    stale = propose(client, fact, valid_from=JUL, valid_to=SEP)
    store.commit(SCOPE, FactInput(fact.slot, fact.value, "2028-01-01T00:00:00Z", None, fact.evidence, fact.ontology_version),
                 recorded_at="2026-11-10T00:00:00Z", command_id="disjoint", expected_revision=fact.revision)
    assert review(client, stale).status_code == 409
    assert facts_at(client, fact, AUG, LATER)[0]["version_id"] == fact.version_id
    assert not any(row["payload"]["type"] == "FactRetracted" for row in store.pending_outbox(SCOPE))
    fresh = propose(client, fact, valid_from=JUL, valid_to=SEP)
    from ontology_fusion.ontology import OntologyBundle
    old = runtime.pipeline.bundle
    runtime.pipeline.bundle = OntologyBundle(old.ttl, old.profile.model_copy(update={"version": "changed"}))
    assert review(client, fresh).status_code == 409
    assert review(client, rejected, "reject").json()["status"] == "rejected"


def test_retractions_respect_identity_scope_and_clock(api):
    client, runtime, verifier, versions = api
    fact = versions["HasCoverage"]
    proposal = propose(client, fact)
    url = BASE + "/retractions"
    sha = proposal["proposal_sha256"]
    other = url.replace("submission-001", "another-submission")
    assert client.post(other, json={"version_id": fact.version_id, "reason": WHY}).status_code == 404
    assert client.get(f"{other}/{sha}").status_code == 404
    assert client.get(f"{url}/{sha}".replace("/insurance/", "/ungranted/")).status_code == 403
    verifier.verify.return_value = demo_principal().model_copy(update={"roles": frozenset({"Knowledge.Ingest"})})
    assert review(client, proposal).status_code == 403 and client.get(f"{url}/{sha}").status_code == 403
    verifier.verify.return_value = demo_principal().model_copy(update={"roles": frozenset({"Fact.Approver"})})
    assert client.post(url, json={"version_id": fact.version_id, "reason": WHY}).status_code == 403
    assert client.get(f"{url}/{sha}").json()["target_fact"] is None
    runtime.pipeline.clock = lambda: OLD
    assert review(client, proposal).status_code == 409
    assert len(runtime.pipeline.store.history(SCOPE, fact.slot)) == 1
    verifier.verify.return_value = demo_principal().model_copy(update={"tenant_id": "another-tenant"})
    assert client.post(url, json={"version_id": fact.version_id, "reason": WHY}).status_code == 404
    assert client.get(f"{url}/{sha}").status_code == 404
    assert client.post(url, json={"version_id": fact.version_id, "reason": WHY, "recorded_at": NOW}).status_code == 422


def test_audit_write_failure_rolls_back_version_closure_splits_checkpoint_and_outbox(api, monkeypatch):
    client, runtime, _, versions = api
    store = runtime.pipeline.store
    target = versions["EachOccurrenceLimit"]
    proposal = propose(client, target, valid_from=JUL, valid_to=SEP)
    pending = store.pending_outbox(SCOPE)
    session = store._session

    class FailCommandWrite:
        def __init__(self, cursor):
            self.cursor = cursor

        def execute(self, statement, params):
            if statement.startswith("INSERT INTO of_commands "):
                raise RuntimeError("synthetic command write failure")
            return self.cursor.execute(statement, params)

    @contextmanager
    def failing_session(*, write=False, scope=None):
        with session(write=write, scope=scope) as cursor:
            yield FailCommandWrite(cursor) if write else cursor

    with monkeypatch.context() as patch:
        patch.setattr(store, "_session", failing_session)
        with pytest.raises(RuntimeError, match="synthetic command write failure"):
            review(client, proposal)
    assert store.history(SCOPE, target.slot) == [target]
    assert store.revision(SCOPE, target.slot) == target.revision
    assert store.pending_outbox(SCOPE) == pending
    assert store.retraction_decision(SCOPE, proposal["proposal_sha256"]) is None
    assert review(client, proposal).json()["status"] == "retracted"
