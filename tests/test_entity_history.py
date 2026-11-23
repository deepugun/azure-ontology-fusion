"""Read approved canonical evidence at independently selected business and recording times."""
from hashlib import sha256
import os
from pathlib import Path
from unittest.mock import Mock

from fastapi.testclient import TestClient
import pytest

from ontology_fusion.api import create_app
from ontology_fusion.auth import demo_principal
from ontology_fusion.runtime import create_runtime
from ontology_fusion.temporal import (EntityHistoryLimit, Evidence, FactInput, FactSlot, PostgreSQLFactStore,
                                      Scope, SQLiteFactStore, iso)
from scripts.demo_postgres_graph import isolated_schema


ROOT = Path(__file__).resolve().parents[1]
BASE = "/knowledge/insurance/submissions/submission-001/entities"
SCOPE = Scope("demo-tenant", "insurance", "submission-001")
SUBJECT = "urn:policy:GL-2026-001"
PREDICATE = "urn:coverage:limit"
JAN = "2026-01-01T00:00:00Z"
FEB = "2026-02-01T00:00:00Z"
MAR = "2026-03-01T00:00:00Z"
APR = "2026-04-01T00:00:00Z"
MAY = "2026-05-01T00:00:00Z"
JUN = "2026-06-01T00:00:00Z"
JUL = "2026-07-01T00:00:00Z"


def evidence(source):
    return Evidence(source, "page 1", f"Coverage in {source}", sha256(source.encode()).hexdigest())


def commit(store, value, recorded, *, source="policy", subject=SUBJECT, predicate=PREDICATE, qualifiers=None,
           start=JAN, end=None, scope=SCOPE, release="v1", citations=None):
    slot = FactSlot(subject, predicate, qualifiers or {})
    revision = store.revision(scope, slot)
    fact = FactInput(slot, value, start, end, citations or (evidence(source),), release)
    return store.commit(scope, fact, recorded_at=recorded, command_id=f"{slot.key}:{revision}", expected_revision=revision)


def coordinates(v1=APR, k1=FEB, v2=APR, k2=JUN):
    return {"subject": SUBJECT, "before_valid_at": v1, "before_known_at": k1,
            "after_valid_at": v2, "after_known_at": k2}


@pytest.fixture
def api(tmp_path):
    runtime = create_runtime(ROOT, tmp_path)
    runtime.local = False
    runtime.release_knowledge_base = "insurance"
    verifier = Mock()
    verifier.verify.return_value = demo_principal()
    try:
        with TestClient(create_app(runtime, verifier), headers={"Authorization": "Bearer fixture"}) as client:
            yield client, runtime, verifier
    finally:
        runtime.pipeline.store.close()


def test_staged_sample_becomes_visible_only_after_http_approval(api):
    client, runtime, _ = api
    runtime.pipeline.clock = lambda: JUN
    submission = BASE.removesuffix("/entities")
    staged = client.put(submission + "/documents/policy", headers={"Content-Type": "text/markdown"},
                        content=(ROOT / "examples/submission/submission.md").read_bytes())
    assert staged.status_code == 202
    candidate = staged.json()
    slot = candidate["facts"][0]["slot"]
    params = {"subject": slot["subject"], "predicate": slot["predicate"], "known_at": JUN}
    assert client.get(BASE + "/timeline", params=params).json()["state"] == "no_data"
    receipt = client.post(submission + "/reviews/" + candidate["run_id"],
                          json={"decision": "approve", "rationale": "Reviewed the sample policy evidence.",
                                "candidate_sha256": candidate["candidate_sha256"]})
    assert receipt.status_code == 200 and receipt.json()["status"] == "committed"
    version = client.get(BASE + "/timeline", params=params).json()["versions"][0]
    assert version["version_id"] in receipt.json()["version_ids"]
    assert version["evidence"] == candidate["facts"][0]["evidence"]


def test_timeline_shows_only_evidence_and_lineage_available_at_cutoff(api):
    client, runtime, _ = api
    store = runtime.pipeline.store
    original = commit(store, 1900000, FEB)
    commit(store, 2000000, MAY, source="endorsement", start=MAR, end=JUN)
    commit(store, "private", FEB, subject="urn:other:GL-2026-001")
    params = {"subject": SUBJECT, "known_at": APR}
    data = client.get(BASE + "/timeline", params=params).json()
    assert data["state"] == "present" and len(data["versions"]) == 1
    first = data["versions"][0]
    assert first["version_id"] == original.version_ids[0]
    assert first["recorded_to"] is None and first["evidence"][0]["source_id"] == "policy"

    complete = client.get(BASE + "/timeline", params={**params, "known_at": MAY}).json()["versions"]
    assert len(complete) == 4
    assert complete[0]["recorded_to"] == iso(MAY)
    assert [v["derived_from"] for v in complete].count(first["version_id"]) == 2
    selected = client.get(BASE + "/timeline", params={**params, "known_at": MAY, "valid_at": APR}).json()
    assert [v["value"] for v in selected["versions"]] == [1900000, 2000000]
    assert selected["versions"][1]["evidence"] == [vars(evidence("endorsement"))]


def test_compare_distinguishes_correction_new_evidence_ontology_and_unchanged_splits(api):
    client, runtime, _ = api
    store = runtime.pipeline.store
    commit(store, "1900000", FEB)
    commit(store, "2000000", MAY, source="endorsement", start=MAR, end=JUN)
    commit(store, "retained", FEB, predicate="urn:policy:coverage")
    commit(store, "retained", MAY, source="binder", predicate="urn:policy:coverage")
    commit(store, True, FEB, predicate="urn:policy:active")
    commit(store, True, MAY, predicate="urn:policy:active", release="v2")
    citations = (evidence("policy"), evidence("schedule"))
    commit(store, "GL-2026-001", FEB, predicate="urn:policy:id", citations=citations)
    commit(store, "GL-2026-001", MAY, predicate="urn:policy:id", citations=citations[::-1])
    result = client.get(BASE + "/changes", params=coordinates()).json()
    assert result["before_count"] == result["after_count"] == 4
    assert result["before"] == {"valid_at": iso(APR), "known_at": iso(FEB)}
    changes = {item["kind"]: item for item in result["changes"]}
    assert set(changes) == {"value_changed", "evidence_changed", "ontology_changed"}
    change = changes["value_changed"]
    assert change["changed_fields"] == ["value", "evidence"]
    assert change["before"]["value"] == "1900000" and change["before"]["recorded_to"] is None
    assert change["after"]["value"] == "2000000" and change["after"]["evidence"][0]["source_id"] == "endorsement"
    assert changes["evidence_changed"]["changed_fields"] == ["evidence"]
    assert changes["ontology_changed"]["changed_fields"] == ["ontology_version"]
    # An unchanged interval can acquire a new version ID when another valid-time slice is corrected.
    outside = coordinates(v1=JUL, v2=JUL) | {"predicate": PREDICATE}
    result = client.get(BASE + "/changes", params=outside).json()
    assert result["state"] == "present" and not result["changes"]


def test_compare_business_expiry_and_qualifiers_preserve_slot_identity(api):
    client, runtime, _ = api
    commit(runtime.pipeline.store, "100", FEB, end=MAY, qualifiers={"layer": "primary"})
    commit(runtime.pipeline.store, "200", FEB, start=MAY, qualifiers={"layer": "excess"})
    result = client.get(BASE + "/changes", params=coordinates(v1=APR, v2=MAY, k2=FEB)).json()
    assert result["before_count"] == result["after_count"] == 1
    changes = {item["kind"]: item for item in result["changes"]}
    assert changes["removed"]["before"]["slot"]["qualifiers"] == {"layer": "primary"}
    assert changes["removed"]["after"] is None and changes["added"]["before"] is None
    assert changes["added"]["after"]["slot"]["qualifiers"] == {"layer": "excess"}


@pytest.mark.parametrize("suffix,params", [("/timeline", {"subject": SUBJECT, "known_at": JUN}),
                                          ("/changes", coordinates())])
def test_reads_require_current_grants_and_match_scope_even_for_identical_ids(api, suffix, params):
    client, runtime, verifier = api
    other_scopes = (Scope("another-tenant", "insurance", "submission-001"),
                    Scope("demo-tenant", "other", "submission-001"), Scope("demo-tenant", "insurance", "other"))
    for scope in other_scopes:
        commit(runtime.pipeline.store, "PRIVATE_OTHER_SCOPE", FEB, scope=scope)
    response = client.get(BASE + suffix, params=params)
    assert response.status_code == 200 and response.json()["state"] == "no_data"
    assert "PRIVATE_OTHER_SCOPE" not in response.text
    assert client.get(BASE + suffix, params=params | {"tenant": "another-tenant"}).status_code == 422
    denied = BASE.replace("/insurance/", "/other/")
    assert client.get(denied + suffix, params=params).status_code == 403
    verifier.verify.return_value = demo_principal().model_copy(update={"roles": frozenset({"Knowledge.Ingest"})})
    assert client.get(BASE + suffix, params=params).status_code == 403
    client.headers.pop("Authorization")
    assert client.get(BASE + suffix, params=params).status_code == 401


def test_count_and_byte_budgets_never_return_partial_changes(api, monkeypatch):
    client, runtime, _ = api
    store = runtime.pipeline.store
    for predicate in (PREDICATE, "urn:policy:other"):
        commit(store, 1, FEB, predicate=predicate)
        commit(store, 2, MAY, predicate=predicate)
    assert client.get(BASE + "/changes", params=coordinates() | {"limit": 1}).status_code == 422
    response = client.get(BASE + "/changes", params=coordinates() | {"limit": 1, "predicate": PREDICATE})
    assert response.status_code == 200 and len(response.json()["changes"]) == 1
    assert client.get(BASE + "/timeline", params={"subject": SUBJECT, "known_at": JUN, "limit": 2}).status_code == 422
    commit(store, "x" * 530000, MAY, predicate="urn:policy:large")
    monkeypatch.setattr(store, "_version", Mock(side_effect=AssertionError("Oversized row was hydrated")))
    for url, params in (("/timeline", {"subject": SUBJECT, "known_at": JUN}), ("/changes", coordinates())):
        result = client.get(BASE + url, params=params | {"predicate": "urn:policy:large"})
        assert result.status_code == 422 and "Narrow" in result.json()["detail"]


def test_bad_queries_and_historical_absence(api):
    client, runtime, _ = api
    commit(runtime.pipeline.store, 1, MAY)
    params = {"known_at": APR, "subject": SUBJECT}
    assert client.get(BASE + "/timeline", params=params).json()["versions"] == []
    for override in ({"subject": "GL-2026-001"}, {"known_at": "2026-05-01"}, {"predicate": "limit"},
                     {"limit": 201}, {"knowledge_base": "other"}):
        assert client.get(BASE + "/timeline", params=params | override).status_code == 422


@pytest.mark.postgres
def test_postgres_entity_selection_and_comparison_use_bounded_canonical_reads(api, monkeypatch):
    dsn = os.getenv("FUSION_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set FUSION_TEST_POSTGRES_DSN for the disposable PostgreSQL test")
    client, runtime, _ = api
    with isolated_schema(dsn) as schema:
        store = PostgreSQLFactStore(schema.connect)
        monkeypatch.setattr(runtime.pipeline, "store", store)
        commit(store, True, FEB)
        commit(store, 1, MAY)
        commit(store, "other", MAY, subject="urn:other:GL-2026-001")
        timeline = client.get(BASE + "/timeline", params={"subject": SUBJECT, "known_at": JUN})
        assert timeline.status_code == 200 and len(timeline.json()["versions"]) == 2
        result = client.get(BASE + "/changes", params=coordinates() | {"predicate": PREDICATE, "limit": 1})
        assert result.status_code == 200
        assert [row["changed_fields"] for row in result.json()["changes"]] == [["value"]]


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
def predicate_store(request):
    if request.param == "sqlite":
        store = SQLiteFactStore()
        try:
            yield store
        finally:
            store.close()
    else:
        dsn = os.getenv("FUSION_TEST_POSTGRES_DSN")
        if not dsn:
            pytest.skip("Set FUSION_TEST_POSTGRES_DSN for the disposable PostgreSQL test")
        with isolated_schema(dsn) as schema:
            yield PostgreSQLFactStore(schema.connect)


def test_predicate_snapshot_sizes_only_matching_scope_dates_and_predicates(predicate_store, monkeypatch):
    store = predicate_store
    commit(store, "original", FEB)
    commit(store, "corrected", MAY)
    commit(store, "x" * 550000, FEB, predicate="urn:other:unrelated")
    commit(store, "y" * 550000, FEB, scope=Scope("private", "insurance", "submission-001"))
    commit(store, "z" * 550000, JUL, subject="urn:policy:future-correction")
    dates = {"valid_at": MAR, "known_at": APR}
    values = store.as_of_predicates(SCOPE, **dates, predicates={PREDICATE, "urn:other:missing"})
    assert len(values) == 1 and values[0].value == "original" and values[0].recorded_to is None
    assert store.as_of_predicates(SCOPE, **dates, predicates=["urn:other:missing"]) == []
    monkeypatch.setattr(store, "_version", Mock(side_effect=AssertionError("Overbudget payload hydrated")))
    with pytest.raises(EntityHistoryLimit):
        store.as_of_predicates(SCOPE, **dates, predicates=[PREDICATE, "urn:other:unrelated"])
    with pytest.raises(EntityHistoryLimit):
        store.as_of_predicates(SCOPE, valid_at=MAR, known_at=JUL, predicates=[PREDICATE])
    for invalid in ([], [PREDICATE] * 2, [f"urn:test:{i}" for i in range(33)], ["not-an-iri"]):
        with pytest.raises(ValueError):
            store.as_of_predicates(SCOPE, **dates, predicates=invalid)


def test_predicate_snapshot_refuses_to_classify_from_a_partial_population(predicate_store):
    store = predicate_store
    facts = [FactInput(FactSlot(SUBJECT, PREDICATE, {"layer": i}), i, JAN, evidence=(evidence("schedule"),),
                      ontology_version="v1") for i in range(200)]
    store.commit_many(SCOPE, facts, recorded_at=FEB, command_id="coverage-layers", expected_revisions=[0] * 200)
    dates = {"valid_at": MAR, "known_at": APR}
    assert len(store.as_of_predicates(SCOPE, **dates, predicates=[PREDICATE])) == 200
    commit(store, 200, FEB, qualifiers={"layer": 200})
    with pytest.raises(EntityHistoryLimit):
        store.as_of_predicates(SCOPE, **dates, predicates=[PREDICATE])
