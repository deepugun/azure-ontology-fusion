from pathlib import Path
from unittest.mock import Mock

from fastapi.testclient import TestClient
import pytest

from ontology_fusion.api import create_app
from ontology_fusion.api_evals import AFTER, AUGUST, BEFORE
from ontology_fusion.auth import demo_principal
from ontology_fusion.demo import run_demo
from ontology_fusion.runtime import create_runtime

ROOT = Path(__file__).resolve().parents[1]
BASE = "/knowledge/insurance/submissions/submission-001"
CATALOG = "/knowledge/insurance/guidelines/gl-minimum-limit"
TIMES = {"valid_at": AUGUST, "known_at": AFTER}
DEFINITION = {"policy_version": "reviewed-edition", "policy_reference": "internal-policy-library/item-45",
              "minimum_usd": "2500000.0", "valid_from": "2026-07-01T01:00:00+01:00", "valid_to": "2027-01-01T00:00:00Z"}


@pytest.fixture
def setup(tmp_path):
    seed = run_demo(ROOT, tmp_path)
    rt = create_runtime(ROOT, tmp_path)
    rt.pipeline.clock = lambda: BEFORE
    rt.local = False
    rt.release_knowledge_base = "insurance"
    auth = Mock()
    auth.verify.return_value = demo_principal()
    try:
        with TestClient(create_app(rt, auth), headers={"Authorization": "Bearer fixture"}) as client:
            yield client, rt, auth, seed
    finally:
        rt.pipeline.store.close()


def _pin(client, run):
    r = client.get(BASE + "/reviews/" + run)
    r.raise_for_status()
    return {k: r.json()[k] for k in ("run_id", "candidate_sha256")}


def test_candidate_comparison_uses_time_and_complete_slots(setup):
    c, _, auth, seed = setup
    one, two = _pin(c, seed["run_id"]), _pin(c, seed["correction_run_id"])
    path = BASE + "/claim-comparisons"
    body = {"left": one, "right": two, "valid_at": "2026-06-30T23:59:59+00:00"}
    before = c.post(path, json=body)
    before.raise_for_status()
    assert before.json()["claims"] and all(x["state"] == "left_only" for x in before.json()["claims"])
    body["valid_at"] = AUGUST
    changed = [x for x in c.post(path, json=body).json()["claims"] if x["state"] == "different_values"]
    assert len(changed) == 1
    assert changed[0]["slot"]["qualifiers"] == {"currency": "USD", "basis": "each-occurrence"}
    assert changed[0]["right"]["fact_index"] == 0
    assert c.post(path, json={**body, "right": one}).status_code == 422
    assert c.post(path, json={**body, "right": {**two, "candidate_sha256": "0" * 64}}).status_code == 409
    assert c.post(path.replace("submission-001", "other"), json=body).status_code == 404
    auth.verify.return_value = demo_principal().model_copy(update={"roles": frozenset({"Knowledge.Ingest"})})
    assert c.post(path, json=body).status_code == 403


def test_scoped_search_returns_only_ranked_approved_matching_fields(setup):
    c, _, auth, _ = setup
    path = BASE + "/evidence/search"
    body = {**TIMES, "query": "each occurrence limit", "limit": 1}
    before = c.post(path, json={**body, "known_at": BEFORE}).json()
    after = c.post(path, json=body).json()
    for response, amount in ((before, "2000000"), (after, "3000000")):
        assert len(response["hits"]) == 1 and response["total_matches"] >= 2
        hit = response["hits"][0]
        assert hit["field"] == "eachOccurrenceLimit" and hit["via_relationship"] is None
        assert hit["fact"]["value"]["value"] == amount and hit["fact"]["recorded_to"] is None
        assert hit["matched_terms"] == ["each", "limit", "occurrence"]
    assert c.post(path, json={**body, "root_subject": "urn:unconnected"}).json()["hits"] == []
    assert c.post(path, json={**body, "root_subject": "invalid"}).status_code == 422
    assert c.post(path, json={**body, "query": "???"}).status_code == 422
    assert c.post(path.replace("submission-001", "other"), json=body).json()["hits"] == []
    auth.verify.return_value = demo_principal().model_copy(update={"roles": frozenset({"Fact.Approver"})})
    assert c.post(path, json=body).status_code == 403


def test_steward_release_pins_scope_approval_and_effective_interval(setup):
    c, rt, auth, _ = setup
    draft = c.post(CATALOG + "/preview", json=DEFINITION).json()
    assert draft["definition"]["minimum_usd"] == "2500000.00"
    assert draft["definition"]["valid_from"] == "2026-07-01T00:00:00.000000Z"
    publish = {"definition": DEFINITION, "expected_definition_sha256": draft["definition_sha256"],
               "rationale": "Approved referenced threshold for the current policy term."}
    assert c.post(CATALOG + "/releases", json={**publish, "definition": {**DEFINITION, "minimum_usd": "1"}}).status_code == 409
    auth.verify.return_value = demo_principal().model_copy(update={"roles": frozenset({"Knowledge.Read"})})
    assert c.post(CATALOG + "/releases", json=publish).status_code == 403
    auth.verify.return_value = demo_principal()
    release = c.post(CATALOG + "/releases", json=publish)
    release.raise_for_status()
    rt.pipeline.clock = lambda: AFTER
    assert c.post(CATALOG + "/releases", json=publish).json() == release.json()
    different = {**publish, "rationale": "A materially different attestation for the same release."}
    assert c.post(CATALOG + "/releases", json=different).status_code == 409
    revision = {**DEFINITION, "minimum_usd": "1"}
    other = c.post(CATALOG + "/preview", json=revision).json()
    assert c.post(CATALOG + "/releases", json={**publish, "definition": revision,
                  "expected_definition_sha256": other["definition_sha256"]}).status_code == 409
    sha = release.json()["guideline_sha256"]
    path = BASE + "/assessments/gl-guidelines/" + sha
    assert c.post(path, json={**TIMES, "valid_at": DEFINITION["valid_to"]}).status_code == 409
    assert c.post(path, json={**TIMES, "valid_at": "2026-06-30T23:59:59Z"}).status_code == 409
    assert c.post(path, json={**TIMES, "known_at": "2026-11-09T23:59:59Z"}).status_code == 409
    start = c.post(path, json={**TIMES, "valid_at": DEFINITION["valid_from"], "known_at": BEFORE})
    assert start.json()["outcome"] == "below_minimum"
    assert start.json()["rule"]["guideline_sha256"] == sha
    auth.verify.return_value = demo_principal().model_copy(update={"tenant_id": "another-tenant"})
    assert c.get(f"{CATALOG}/releases/{sha}").status_code == 404
    auth.verify.return_value = demo_principal()
    key = next(rt.pipeline.archive.root.rglob(f"releases/{sha}.json"))
    key.write_text(key.read_text().replace("internal-policy-library", "altered-policy-library"))
    assert c.get(f"{CATALOG}/releases/{sha}").status_code == 409
    assert c.post(path, json=TIMES).status_code == 409


def test_claim_comparison_respects_the_datatype_value_space():
    from ontology_fusion.claim_comparison import _same_value

    def literal(kind, value):
        return {"datatype": f"http://www.w3.org/2001/XMLSchema#{kind}", "value": value}

    assert _same_value(literal("decimal", "2000000.00"), literal("decimal", "2000000"))
    assert not _same_value(literal("decimal", "2000000.00"), literal("decimal", "2000000.01"))
    assert not _same_value(literal("string", "0001"), literal("string", "1"))


@pytest.mark.parametrize(("attribute", "replacement"), [("datatype", "date"), ("domain", "urn:different-domain")])
def test_search_rechecks_current_field_after_release_label_reuse(setup, attribute, replacement):
    c, rt, _, _ = setup
    field = next(f for f in rt.pipeline.bundle.profile.fields if f.name == "eachOccurrenceLimit")
    setattr(field, attribute, replacement)
    r = c.post(BASE + "/evidence/search", json={**TIMES, "query": "occurrence", "limit": 10})
    r.raise_for_status()
    assert all(hit["field"] != field.name for hit in r.json()["hits"])


def test_route_telemetry_uses_static_operation_and_status(setup, caplog):
    c, _, _, _ = setup
    with caplog.at_level("INFO", logger="ontology_fusion"):
        response = c.post(BASE + "/evidence/search", json={**TIMES, "query": "never-log-this-source"})
    assert response.status_code == 200
    events = [r for r in caplog.records if r.name == "ontology_fusion" and r.msg == "api_request"]
    assert len(events) == 1 and events[0].status_code == 200 and events[0].duration_ms >= 0
    assert events[0].operation == "search_approved_evidence"
    assert "never-log-this-source" not in str(vars(events[0]))
