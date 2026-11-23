"""A reviewer retains an exact GL assessment, then replays it after the endorsement."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
import pytest
from rdflib import RDFS, URIRef, XSD

from ontology_fusion.api import create_app
from ontology_fusion.auth import demo_principal
from ontology_fusion.contracts import digest
from ontology_fusion.application_profile import validate_application_profile
from ontology_fusion.ontology import OntologyBundle, parse_ttl
from ontology_fusion.runtime import create_runtime

PROJECT = Path(__file__).resolve().parents[1]
BASE = "/knowledge/insurance/submissions/submission-001"
DECISIONS = BASE + "/decisions/gl-minimum-limit"
ASSESS = BASE + "/assessments/gl-minimum-limit"
QUERY = {"valid_at": "2026-08-01T00:00:00Z", "known_at": "2026-11-05T00:00:00Z", "minimum_usd": "2500000"}
RATIONALE = "Reviewed the original GL occurrence limit and the submitted threshold."
ENDORSEMENT = "Endorsement E-01 increases the each occurrence limit to $3,000,000 USD effective 2026-07-01."


def approve(client, candidate):
    response = client.post(BASE + "/reviews/" + candidate["run_id"], json={
        "candidate_sha256": candidate["candidate_sha256"], "decision": "approve",
        "rationale": "Checked the supporting source span for each field."})
    response.raise_for_status()


def reviewed_request(client, query=QUERY):
    response = client.post(ASSESS, json=query)
    response.raise_for_status()
    report = response.json()
    return {**query, "expected_rule_sha256": report["rule_sha256"], "expected_basis_sha256": report["basis_sha256"],
            "rationale": RATIONALE}


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("FUSION_ONTOLOGY_DIR", str(PROJECT / "ontology/baseline"))
    monkeypatch.setenv("FUSION_RECOVERY_PASSES", "0")
    monkeypatch.delenv("FUSION_DOCUMENT_ACCESS_FILE", raising=False)
    runtime = create_runtime(PROJECT, tmp_path)
    runtime.local = False
    runtime.release_knowledge_base = "insurance"
    runtime.pipeline.clock = lambda: "2026-11-01T00:00:00Z"
    verifier = Mock()
    verifier.verify.return_value = demo_principal()
    with TestClient(create_app(runtime, verifier), headers={"Authorization": "Bearer fixture"}) as client:
        raw = (PROJECT / "examples/submission/submission.md").read_bytes()
        candidate = client.put(BASE + "/documents/submission-001", content=raw, headers={"Content-Type": "text/markdown"}).json()
        approve(client, candidate)
        runtime.pipeline.clock = lambda: "2026-11-10T00:00:00Z"
        yield client, runtime, verifier, candidate
    runtime.pipeline.store.close()


def test_retained_decision_replays_after_correction_and_new_ontology(app, tmp_path):
    client, runtime, _, candidate = app
    body = reviewed_request(client)
    first = client.post(DECISIONS, json=body)
    assert first.status_code == 201
    receipt = first.json()
    decision = receipt["decision"]
    assert receipt["decision_sha256"] == digest(decision)
    assert decision["reviewer"] == demo_principal().subject_id
    assert decision["approved_at"] == "2026-11-10T00:00:00.000000Z"
    assert decision["rationale"] == RATIONALE and decision["scope"] == candidate["scope"]
    assert decision["assessment"] == client.post(ASSESS, json=QUERY).json()
    assert decision["assessment"]["outcome"] == "below_minimum" and len(decision["assessment"]["inputs"]) == 5
    url = DECISIONS + "/" + receipt["decision_sha256"]
    assert client.get(url).json() == receipt

    runtime.pipeline.clock = lambda: "2026-11-15T00:00:00Z"
    corrected = client.post(BASE + "/corrections", json={
        "original_run": candidate["run_id"], "field_name": "eachOccurrenceLimit", "value": "3000000",
        "quote": ENDORSEMENT, "valid_from": "2026-07-01T00:00:00Z"}).json()
    approve(client, corrected)
    updated = {**QUERY, "known_at": "2026-11-15T00:00:00Z"}
    assert client.post(ASSESS, json=updated).json()["outcome"] == "meets_minimum"
    assert client.post(DECISIONS, json={**body, **updated}).status_code == 409
    second = client.post(DECISIONS, json=reviewed_request(client, updated)).json()
    assert second["decision_sha256"] != receipt["decision_sha256"]
    bundle = runtime.pipeline.bundle
    runtime.pipeline.bundle = OntologyBundle(bundle.ttl, bundle.profile.model_copy(update={"version": "next-release"}))
    assert client.post(ASSESS, json=QUERY).json()["reason"] == "ontology_version_mismatch"
    for historical in (first.json(), second):
        endpoint = DECISIONS + "/" + historical["decision_sha256"]
        assert client.post(endpoint + "/replay").json() == {"state": "verified", "receipt": historical}
    assert client.post(DECISIONS, json={**body, "minimum_usd": "2500000.00"}).json() == receipt
    restarted = create_runtime(PROJECT, tmp_path)
    try:
        with TestClient(create_app(restarted)) as reader:
            assert reader.get(url).json() == receipt
            assert reader.post(url + "/replay").json()["state"] == "verified"
    finally:
        restarted.pipeline.store.close()


def test_only_current_authorized_approvers_can_record_and_scoped_readers_can_replay(app, tmp_path, monkeypatch):
    client, _, verifier, _ = app
    body = reviewed_request(client)
    receipt = client.post(DECISIONS, json=body).json()
    url = DECISIONS + "/" + receipt["decision_sha256"]
    principal = demo_principal()
    verifier.verify.return_value = principal.model_copy(update={"roles": frozenset({"Knowledge.Read"})})
    assert client.post(DECISIONS, json=body).status_code == 403
    assert client.get(url).json() == receipt
    assert client.post(url + "/replay").json()["state"] == "verified"
    verifier.verify.return_value = principal.model_copy(update={"roles": frozenset({"Fact.Approver"})})
    assert client.post(DECISIONS, json=body).status_code == 403
    assert client.get(url).status_code == 403
    verifier.verify.return_value = principal.model_copy(update={"knowledge_bases": frozenset()})
    assert client.post(url + "/replay").status_code == 403
    verifier.verify.return_value = principal.model_copy(update={"tenant_id": "another-tenant"})
    assert client.get(url).status_code == 404
    verifier.verify.return_value = principal
    assert client.get(url.replace("submission-001", "another-submission")).status_code == 404
    assert client.get(url, headers={"Authorization": ""}).status_code == 401
    policy = tmp_path / "document-access.json"
    policy.write_text(json.dumps({"version": 1, "submissions": []}), encoding="utf-8")
    monkeypatch.setenv("FUSION_DOCUMENT_ACCESS_FILE", str(policy))
    assert client.get(url).status_code == 403
    assert client.post(url + "/replay").status_code == 403
    assert client.post(DECISIONS, json=body).status_code == 403


def test_mismatched_inconclusive_future_or_damaged_decision_fails_closed(app):
    client, runtime, _, _ = app
    body = reviewed_request(client)
    for field in ("expected_rule_sha256", "expected_basis_sha256"):
        assert client.post(DECISIONS, json={**body, field: "0" * 64}).status_code == 409
    assert client.post(DECISIONS, json={**body, "minimum_usd": "2000000"}).status_code == 409
    for known in ("2026-09-01T00:00:00Z", "2026-11-20T00:00:00Z"):
        precondition = reviewed_request(client, {**QUERY, "known_at": known})
        assert client.post(DECISIONS, json=precondition).status_code == 409
    receipt = client.post(DECISIONS, json=body).json()
    url = DECISIONS + "/" + receipt["decision_sha256"]
    with patch.object(runtime.pipeline.store, "as_of_predicates", return_value=[]):
        assert client.post(url + "/replay").status_code == 409
        assert client.get(url).json() == receipt
    key = next(runtime.pipeline.archive.root.rglob("receipts/" + receipt["decision_sha256"] + ".json"))
    damaged = json.loads(key.read_bytes())
    damaged["decision"]["rationale"] = "Modified after publication."
    key.write_text(json.dumps(damaged), encoding="utf-8")
    assert client.get(url).status_code == 409
    assert client.post(url + "/replay").status_code == 409
    assert client.post(DECISIONS, json=body).status_code == 409


def test_interrupted_publish_and_concurrent_retries_return_the_original_approval(app):
    client, runtime, _, _ = app
    body = reviewed_request(client)
    archive = runtime.pipeline.archive
    publish = archive.put_immutable

    def interrupted(key, data, content_type):
        if "/receipts/" in key:
            raise OSError("fixture interrupted after the immutable approval was saved")
        return publish(key, data, content_type)

    with patch.object(archive, "put_immutable", side_effect=interrupted), pytest.raises(OSError):
        client.post(DECISIONS, json=body)
    runtime.pipeline.clock = lambda: "2026-11-16T00:00:00Z"
    receipt = client.post(DECISIONS, json=body).json()
    assert receipt["decision"]["approved_at"] == "2026-11-10T00:00:00.000000Z"

    barrier = Barrier(2, timeout=10)

    def race(key, data, content_type):
        if "/approvals/" in key:
            barrier.wait()
        return publish(key, data, content_type)

    updated = {**body, "rationale": "Independent review of the revised decision rationale."}
    times = iter(("2026-11-17T00:00:00Z", "2026-11-18T00:00:00Z"))
    runtime.pipeline.clock = lambda: next(times)
    with patch.object(archive, "put_immutable", side_effect=race), ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: client.post(DECISIONS, json=updated), range(2)))
    assert [r.status_code for r in responses] == [201, 201]
    assert responses[0].json() == responses[1].json()
    assert {path.stem for path in archive.root.rglob("receipts/*.json")} == {
        responses[0].json()["decision_sha256"], receipt["decision_sha256"]}


def publish_guideline(client, runtime):
    catalog = "/knowledge/insurance/guidelines/gl-minimum-limit"
    definition = {"policy_reference": "Fixture GL underwriting guide", "policy_version": "2026.1",
                  "minimum_usd": QUERY["minimum_usd"], "valid_from": "2026-01-01T00:00:00Z"}
    preview = client.post(catalog + "/preview", json=definition).json()
    runtime.pipeline.clock = lambda: "2026-11-02T00:00:00Z"
    response = client.post(catalog + "/releases", json={"definition": definition,
                           "expected_definition_sha256": preview["definition_sha256"], "rationale": RATIONALE})
    response.raise_for_status()
    runtime.pipeline.clock = lambda: "2026-11-10T00:00:00Z"
    return response.json()["guideline_sha256"]


def test_replays_exact_steward_guideline_even_with_an_equal_what_if_threshold(app):
    client, runtime, _, _ = app
    pin = publish_guideline(client, runtime)
    coords = {k: QUERY[k] for k in ("valid_at", "known_at")}
    report = client.post(BASE + "/assessments/gl-guidelines/" + pin, json=coords).json()
    what_if = reviewed_request(client)
    assert report["rule_sha256"] != what_if["expected_rule_sha256"]
    assert report["basis_sha256"] != what_if["expected_basis_sha256"]
    runtime.pipeline.clock = lambda: "2026-11-10T00:00:00Z"
    assert client.post(DECISIONS, json={**what_if, "guideline_sha256": pin}).status_code == 409
    record = {**what_if, "guideline_sha256": pin, "expected_rule_sha256": report["rule_sha256"],
              "expected_basis_sha256": report["basis_sha256"]}
    response = client.post(DECISIONS, json=record)
    response.raise_for_status()
    receipt = response.json()
    assert receipt["decision"]["assessment"] == report
    assert report["rule"]["authority"] == "steward_catalog" and report["rule"]["guideline_sha256"] == pin
    endpoint = DECISIONS + "/" + receipt["decision_sha256"]
    assert client.post(endpoint + "/replay").json() == {"state": "verified", "receipt": receipt}
    saved = next(runtime.pipeline.archive.root.rglob("releases/" + pin + ".json"))
    tampered = json.loads(saved.read_bytes())
    tampered["definition"]["minimum_usd"] = "1.00"
    saved.write_text(json.dumps(tampered), encoding="utf-8")
    assert client.post(endpoint + "/replay").status_code == 409


@pytest.mark.parametrize("change", ["limit datatype", "currency domain", "limit basis", "policy identity", "coverage edge"])
def test_compatible_release_semantics_required_for_new_decisions(app, change):
    client, runtime, _, _ = app
    pin = publish_guideline(client, runtime)
    coords = {k: QUERY[k] for k in ("valid_at", "known_at")}
    catalog_path = BASE + "/assessments/gl-guidelines/" + pin
    body = reviewed_request(client)
    receipt = client.post(DECISIONS, json=body).json()
    bundle = runtime.pipeline.bundle
    profile = bundle.profile.model_copy(deep=True)
    fields = {f.name: f for f in profile.fields}
    graph = parse_ttl(bundle.ttl)
    if change == "limit datatype":
        fields["eachOccurrenceLimit"].datatype = "date"
        graph.set((URIRef(fields["eachOccurrenceLimit"].predicate), RDFS.range, XSD.date))
    elif change == "currency domain":
        fields["currency"].domain = fields["policyNumber"].domain
        graph.set((URIRef(fields["currency"].predicate), RDFS.domain, URIRef(fields["currency"].domain)))
    elif change == "limit basis":
        fields["eachOccurrenceLimit"].qualifiers["basis"] = "general-aggregate"
    elif change == "policy identity":
        profile.identity_field = "legalName"
    else:
        profile.relationships = [r for r in profile.relationships if r.range != fields["coverageType"].domain]
    new_release = OntologyBundle(graph.serialize(format="turtle"), profile)
    validate_application_profile(new_release.profile)
    assert new_release.sha256 != bundle.sha256 and new_release.profile.version == bundle.profile.version
    runtime.pipeline.bundle = new_release

    with patch.object(runtime.pipeline.store, "as_of_predicates", side_effect=AssertionError("Incompatible mapping")):
        plain = client.post(ASSESS, json=QUERY).json()
        catalog = client.post(catalog_path, json=coords).json()
        for report in (plain, catalog):
            assert (report["outcome"], report["reason"], report["inputs"]) == ("abstained", "incompatible_serving_profile", [])
            assert report["observed_usd"] is None and report["serving_ontology_sha256"] == new_release.sha256
        assert client.post(DECISIONS, json={**body, "expected_basis_sha256": plain["basis_sha256"]}).status_code == 409
        assert client.post(DECISIONS, json={**body, "guideline_sha256": pin, "expected_rule_sha256": catalog["rule_sha256"],
                                            "expected_basis_sha256": catalog["basis_sha256"]}).status_code == 409
    assert client.post(DECISIONS + "/" + receipt["decision_sha256"] + "/replay").json()["receipt"] == receipt


def test_withdrawn_guideline_obeys_recorded_time_and_prior_approval_replays(app):
    client, runtime, verifier, _ = app
    pin = publish_guideline(client, runtime)
    edition = "/knowledge/insurance/guidelines/gl-minimum-limit/releases/" + pin
    evaluate = BASE + "/assessments/gl-guidelines/" + pin
    coords = {k: QUERY[k] for k in ("valid_at", "known_at")}
    original_release = client.get(edition).json()
    report = client.post(evaluate, json=coords).json()
    request = {**QUERY, "expected_rule_sha256": report["rule_sha256"], "expected_basis_sha256": report["basis_sha256"],
               "guideline_sha256": pin, "rationale": RATIONALE}
    approved = client.post(DECISIONS, json=request).json()
    assert client.get(edition + "/withdrawal").status_code == 404
    rationale = {"rationale": "Retired this edition after the underwriting guide changed."}
    principal = demo_principal()
    verifier.verify.return_value = principal.model_copy(update={"roles": frozenset({"Knowledge.Read"})})
    assert client.post(edition + "/withdraw", json=rationale).status_code == 403
    verifier.verify.return_value = principal
    boundary = "2026-11-13T00:00:00Z"
    runtime.pipeline.clock = lambda: boundary
    response = client.post(edition + "/withdraw", json=rationale)
    response.raise_for_status()
    withdrawal = response.json()
    assert withdrawal["withdrawn_at"] == "2026-11-13T00:00:00.000000Z"
    assert withdrawal["reviewer"] == principal.subject_id and withdrawal["guideline_sha256"] == pin
    assert digest({k: v for k, v in withdrawal.items() if k != "withdrawal_sha256"}) == withdrawal["withdrawal_sha256"]
    assert client.get(edition + "/withdrawal").json() == withdrawal and client.get(edition).json() == original_release
    runtime.pipeline.clock = lambda: "2026-11-15T00:00:00Z"
    assert client.post(edition + "/withdraw", json=rationale).json() == withdrawal
    assert client.post(edition + "/withdraw", json={"rationale": "A different withdrawal request."}).status_code == 409
    verifier.verify.return_value = principal.model_copy(update={"subject_id": "another-steward"})
    assert client.post(edition + "/withdraw", json=rationale).status_code == 409
    verifier.verify.return_value = principal.model_copy(update={"tenant_id": "another-tenant"})
    assert client.get(edition + "/withdrawal").status_code == 404
    verifier.verify.return_value = principal
    assert client.post(evaluate, json={**coords, "known_at": "2026-11-12T23:59:59.999999Z"}).status_code == 200
    for known in (boundary, "2026-11-15T00:00:00Z"):
        assert client.post(evaluate, json={**coords, "known_at": known}).status_code == 409
    assert client.post(DECISIONS + "/" + approved["decision_sha256"] + "/replay").json()["receipt"] == approved
    assert client.post(DECISIONS, json=request).json() == approved
    assert client.post(DECISIONS, json={**request, "rationale": "A new review after policy retirement."}).status_code == 409

    marker = next(runtime.pipeline.archive.root.rglob("withdrawals/" + pin + ".json"))
    marker.write_text("null", encoding="utf-8")
    assert client.get(edition + "/withdrawal").status_code == 409
    assert client.post(evaluate, json={**coords, "known_at": boundary}).status_code == 409
    assert client.post(edition + "/withdraw", json=rationale).status_code == 409


def test_concurrent_steward_withdrawal_retries_share_one_receipt(app):
    client, runtime, _, _ = app
    pin = publish_guideline(client, runtime)
    edition = "/knowledge/insurance/guidelines/gl-minimum-limit/releases/" + pin
    rationale = {"rationale": "The steward has withdrawn this policy edition."}
    archive = runtime.pipeline.archive
    publish = archive.put_immutable
    barrier = Barrier(2, timeout=10)

    def publish_together(key, content, kind):
        if "/withdrawals/" in key:
            barrier.wait()
        return publish(key, content, kind)

    times = iter(("2026-11-12T00:00:00Z", "2026-11-13T00:00:00Z"))
    runtime.pipeline.clock = lambda: next(times)
    with patch.object(archive, "put_immutable", side_effect=publish_together), ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _: client.post(edition + "/withdraw", json=rationale), range(2)))
    assert [r.status_code for r in responses] == [201, 201]
    assert responses[0].json() == responses[1].json() == client.get(edition + "/withdrawal").json()
