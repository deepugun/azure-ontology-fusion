"""What-if assessments through the normal scoped HTTP application."""
from dataclasses import replace
from pathlib import Path

from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient
import pytest

from ontology_fusion.api import create_app
from ontology_fusion.contracts import digest
from ontology_fusion.demo import run_demo
from ontology_fusion.runtime import create_runtime
from ontology_fusion.temporal import FactInput, Scope


PROJECT = Path(__file__).resolve().parents[1]
ROUTE = "/knowledge/insurance/submissions/submission-001/assessments/gl-minimum-limit"
VALID = "2026-08-01T00:00:00Z"
KNOWN = "2026-11-20T00:00:00Z"
SCOPE = Scope("demo-tenant", "insurance", "submission-001")
LIMIT = "https://example.org/insurance/EachOccurrenceLimit"


@pytest.fixture(scope="module")
def runtime(tmp_path_factory):
    data = tmp_path_factory.mktemp("guideline")
    run_demo(PROJECT, data)
    result = create_runtime(PROJECT, data)
    yield result
    result.pipeline.store.close()


def ask(client, minimum="2500000", valid=VALID, known=KNOWN, route=ROUTE):
    return client.post(route, json={"minimum_usd": minimum, "valid_at": valid, "known_at": known})


def test_temporal_reassessment_has_traceable_evidence_and_no_write(runtime):
    store = runtime.pipeline.store
    before = [f.to_dict() for f in store.history(SCOPE)]
    with TestClient(create_app(runtime)) as client:
        earlier = ask(client, known="2026-11-10T00:00:00Z").json()
        later = ask(client).json()
        march = ask(client, valid="2026-03-01T00:00:00Z").json()
        assert later == ask(client, minimum="2500000.00").json()
        assert [v["outcome"] for v in (earlier, later, march)] == ["below_minimum", "meets_minimum", "below_minimum"]
        assert [v["observed_usd"] for v in (earlier, later, march)] == ["2000000.00", "3000000.00", "2000000.00"]
        old_limit = next(f for f in earlier["inputs"] if f["slot"]["predicate"] == LIMIT)
        historical = next(f for f in store.history(SCOPE) if f.version_id == old_limit["version_id"])
        assert historical.recorded_to.isoformat().startswith("2026-11-15")
        assert old_limit["recorded_to"] is None
        assert len({v["basis_sha256"] for v in (earlier, later, march)}) == 3
        assert earlier["rule_sha256"] == later["rule_sha256"] == digest(later["rule"])
        approved = {f.version_id: f.to_dict() for f in store.as_of(SCOPE, valid_at=VALID, known_at=KNOWN)}
        for record in later["inputs"]:
            assert record == jsonable_encoder(approved[record["version_id"]])
        by_predicate = {record["slot"]["predicate"]: record for record in later["inputs"]}
        rule = later["rule"]
        assert rule["version"] == 2
        policy, edge = by_predicate[rule["policy_predicate"]], by_predicate[rule["relationship_predicate"]]
        limit = by_predicate[LIMIT]
        assert edge["slot"]["subject"] == policy["slot"]["subject"]
        assert edge["slot"]["object_entity"] == limit["slot"]["subject"]
        assert policy["evidence"] and edge["evidence"]
        assert later["basis_sha256"] == digest({
            "scope_key": SCOPE.key, "valid_at": later["valid_at"], "known_at": later["known_at"],
            "rule_sha256": later["rule_sha256"], "serving_ontology_sha256": later["serving_ontology_sha256"],
            "fact_version_ids": sorted(record["version_id"] for record in later["inputs"]),
        })
        assert any("Endorsement E-01" in ev["quote"] and ev["locator"] and len(ev["sha256"]) == 64
                   for ev in limit["evidence"])
    assert before == [f.to_dict() for f in store.history(SCOPE)]


@pytest.mark.parametrize(("minimum", "outcome"), [
    ("2999999.99", "meets_minimum"), ("3000000", "meets_minimum"), ("3000000.01", "below_minimum"),
])
def test_inclusive_exact_decimal_boundary(runtime, minimum, outcome):
    with TestClient(create_app(runtime)) as client:
        result = ask(client, minimum)
        assert result.status_code == 200
        assert result.json()["outcome"] == outcome
        assert result.json()["rule"]["authority"] == "caller_what_if"


def test_missing_information_and_scope_denial(runtime):
    with TestClient(create_app(runtime)) as client:
        result = ask(client, known="2026-01-02T00:00:00Z")
        assert result.status_code == 200
        body = result.json()
        assert body["outcome"] == "abstained" and body["reason"] == "missing_approved_facts"
        assert body["observed_usd"] is None and not body["inputs"]
        assert ask(client, route=ROUTE.replace("/insurance/", "/ungranted/")).status_code == 403
        assert ask(client, minimum="3e6").status_code == 422
        assert ask(client, minimum=3000000).status_code == 422


@pytest.mark.parametrize(("change", "reason"), [
    ("currency_fact", "unit_or_basis_mismatch"),
    ("limit_currency", "unit_or_basis_mismatch"),
    ("limit_basis", "unit_or_basis_mismatch"),
    ("other_coverage", "unsupported_coverage_type"),
    ("ambiguous", "ambiguous_approved_facts"),
    ("missing_edge", "missing_approved_facts"),
    ("missing_root", "missing_approved_facts"),
    ("unrelated_coverage", "policy_coverage_binding_mismatch"),
    ("unrelated_root", "policy_coverage_binding_mismatch"),
    ("ambiguous_root", "ambiguous_approved_facts"),
])
def test_incompatible_approved_evidence_requires_abstention(runtime, tmp_path, change, reason):
    # Replay the scoped approved fact inputs into an isolated store, changing
    # one property of the same submission to exercise an unsupported snapshot.
    isolated = create_runtime(PROJECT, tmp_path)
    try:
        records = runtime.pipeline.store.as_of(SCOPE, valid_at=VALID, known_at=KNOWN)
        for fact in records:
            name = fact.slot.predicate.rsplit("/", 1)[-1]
            if name not in {"Currency", "CoverageType", "EachOccurrenceLimit", "PolicyNumber", "HasCoverage"}:
                continue
            if (change, name) in {("missing_edge", "HasCoverage"), ("missing_root", "PolicyNumber")}:
                continue
            slot, value = fact.slot, fact.value
            if change == "unrelated_coverage" and name == "HasCoverage":
                value = "urn:fixture:unrelated-coverage"
                slot = replace(slot, object_entity=value)
            if change == "unrelated_root" and name == "HasCoverage":
                slot = replace(slot, subject="urn:fixture:unrelated-policy")
            if change == "currency_fact" and slot.predicate.endswith("/Currency"):
                value = {**value, "value": "CAD"}
            if change == "other_coverage" and slot.predicate.endswith("/CoverageType"):
                value = {**value, "value": "Auto"}
            if slot.predicate == LIMIT and change in {"limit_basis", "limit_currency"}:
                qualifier = {"currency": "EUR"} if change == "limit_currency" else {"basis": "aggregate"}
                slot = replace(slot, qualifiers={**slot.qualifiers, **qualifier})
            test_input = FactInput(slot, value, fact.valid_from, fact.valid_to, fact.evidence, fact.ontology_version)
            isolated.pipeline.store.commit(SCOPE, test_input, recorded_at=fact.recorded_from,
                                           command_id=slot.key, expected_revision=0)
            if (change, name) in {("ambiguous", "EachOccurrenceLimit"), ("ambiguous_root", "PolicyNumber")}:
                second = replace(test_input, slot=replace(slot, subject="urn:fixture:other-entity"))
                isolated.pipeline.store.commit(SCOPE, second, recorded_at=fact.recorded_from,
                                               command_id=second.slot.key, expected_revision=0)
        with TestClient(create_app(isolated)) as client:
            result = ask(client)
            assert result.status_code == 200
            decision = result.json()
            assert decision["outcome"] == "abstained" and decision["observed_usd"] is None
            assert decision["reason"] == reason
    finally:
        isolated.pipeline.store.close()
