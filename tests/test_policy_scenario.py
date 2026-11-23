from decimal import Decimal
from unittest.mock import Mock

import pytest

from ontology_fusion.auth import demo_principal
from ontology_fusion.temporal import Scope

import test_guideline_decisions as decisions

guideline_app = decisions.app
TIMES = {key: decisions.QUERY[key] for key in ("valid_at", "known_at")}
CATALOG = "/knowledge/insurance/guidelines/gl-minimum-limit"


@pytest.fixture
def scenario(guideline_app):
    client, runtime, verifier, _ = guideline_app
    pin = decisions.publish_guideline(client, runtime)
    return client, runtime.pipeline, verifier, pin, decisions.BASE + "/scenarios/gl-guidelines/" + pin


def simulate(client, route, amount="2500000.00", **times):
    return client.post(route, json={**TIMES, **times, "assumed_each_occurrence_usd": amount})


def test_scenario_matches_pinned_baseline_keeps_cents_and_cannot_be_submitted_for_approval(scenario, monkeypatch):
    client, pipe, verifier, pin, route = scenario
    actual = client.post(decisions.BASE + "/assessments/gl-guidelines/" + pin, json=TIMES).json()
    verifier.verify.return_value = demo_principal().model_copy(update={"roles": frozenset({"Knowledge.Read"})})
    scope = Scope("demo-tenant", "insurance", "submission-001")
    before = pipe.store.history(scope)
    monkeypatch.setattr(pipe.archive, "put_immutable", Mock(side_effect=AssertionError("scenario wrote an artifact")))
    monkeypatch.setattr(pipe.store, "commit_many", Mock(side_effect=AssertionError("scenario committed facts")))
    for amount, expected in (("2500000", "meets_minimum"), ("2499999.99", "below_minimum"),
                             ("2500000.01", "meets_minimum"), ("0.01", "below_minimum")):
        response = simulate(client, route, amount)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["kind"] == "hypothetical" and result["guideline_sha256"] == pin
        assert result["baseline"] == {
            "outcome": actual["outcome"], "reason": actual["reason"], "observed_usd": "2000000.00",
            "fact_version_ids": [fact["version_id"] for fact in actual["inputs"]]}
        assert len(result["baseline"]["fact_version_ids"]) == 5
        assert result["hypothetical"] == {"assumed_each_occurrence_usd": f"{Decimal(amount):.2f}",
                                          "outcome": expected,
                                          "change_from_baseline_usd": f"{Decimal(amount) - Decimal('2000000'):.2f}"}
        assert {"decision_sha256", "basis_sha256", "rule_sha256"}.isdisjoint(result)
    verifier.verify.return_value = demo_principal()
    assert client.post(decisions.DECISIONS, json=result).status_code == 422
    assert pipe.store.history(scope) == before
    pipe.archive.put_immutable.assert_not_called()
    pipe.store.commit_many.assert_not_called()


def test_no_approved_inputs_causes_hypothetical_abstention_even_for_a_large_assumption(scenario):
    client, _, _, _, route = scenario
    result = simulate(client, route.replace("submission-001", "empty-submission"), "999999999999999.99").json()
    assert result["baseline"] == {"outcome": "abstained", "reason": "missing_approved_facts",
                                  "observed_usd": None, "fact_version_ids": []}
    assert result["hypothetical"]["outcome"] == "abstained"
    assert result["hypothetical"]["change_from_baseline_usd"] is None


def test_scenario_rejects_unknown_not_yet_approved_ineffective_and_withdrawn_guidelines(scenario):
    client, pipe, _, pin, route = scenario
    assert simulate(client, route.replace(pin, "0" * 64)).status_code == 404
    assert simulate(client, route, known_at="2026-11-01T23:59:59Z").status_code == 409
    assert simulate(client, route, valid_at="2025-12-31T23:59:59Z").status_code == 409
    pipe.clock = lambda: "2026-11-06T00:00:00Z"
    withdraw = client.post(CATALOG + "/releases/" + pin + "/withdraw", json={"rationale": "A new approved edition superseded it."})
    assert withdraw.status_code == 201, withdraw.text
    assert simulate(client, route, known_at="2026-11-06T00:00:00Z").status_code == 409
    assert simulate(client, route).status_code == 200


def test_access_checks_precede_catalog_and_fact_reads(scenario, monkeypatch):
    client, pipe, verifier, _, route = scenario
    read = Mock(side_effect=AssertionError("unauthorized catalog read"))
    monkeypatch.setattr(pipe.archive, "read", read)
    verifier.verify.return_value = demo_principal().model_copy(update={"roles": frozenset({"Fact.Approver"})})
    assert simulate(client, route).status_code == 403
    verifier.verify.return_value = demo_principal()
    assert simulate(client, route.replace("/insurance/", "/unknown/")).status_code == 403
    read.assert_not_called()


def test_rejects_malformed_or_unbounded_amounts_missing_clocks_and_extra_assumptions(scenario):
    client, _, _, _, route = scenario
    for value in ("-1", "1e6", "NaN", "0.001", "1" * 16, 123, True):
        assert simulate(client, route, value).status_code == 422
    body = {**TIMES, "assumed_each_occurrence_usd": "1"}
    for field in ("valid_at", "known_at"):
        assert client.post(route, json={k: v for k, v in body.items() if k != field}).status_code == 422
    assert client.post(route, json={**body, "minimum_usd": "0"}).status_code == 422


def test_later_recorded_endorsement_changes_only_the_applicable_baseline(scenario, guideline_app):
    client, pipe, _, _, route = scenario
    original = guideline_app[3]
    pipe.clock = lambda: "2026-11-10T00:00:00Z"
    correction = pipe.stage_correction(demo_principal(), "insurance", "submission-001", original["run_id"],
                                       "eachOccurrenceLimit", "3000000", decisions.ENDORSEMENT, "2026-07-01T00:00:00Z")
    decisions.approve(client, correction)
    early = simulate(client, route).json()
    later = simulate(client, route, known_at="2026-11-11T00:00:00Z").json()
    before_effective = simulate(client, route, valid_at="2026-06-30T00:00:00Z", known_at="2026-11-11T00:00:00Z").json()
    assert early["baseline"]["observed_usd"] == before_effective["baseline"]["observed_usd"] == "2000000.00"
    assert later["baseline"]["observed_usd"] == "3000000.00"
    assert early["hypothetical"]["change_from_baseline_usd"] == "500000.00"
    assert later["hypothetical"]["change_from_baseline_usd"] == "-500000.00"
    assert early["baseline"]["fact_version_ids"] != later["baseline"]["fact_version_ids"]
