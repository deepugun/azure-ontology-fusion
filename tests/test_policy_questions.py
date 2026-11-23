"""Scoped policy questions over the existing submission and its reviewed endorsement."""
from dataclasses import replace
import json
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
import pytest

from ontology_fusion.api import create_app
from ontology_fusion.auth import demo_principal
from ontology_fusion.contracts import ReviewRecord, digest
from ontology_fusion.fixtures import FixtureModel
from ontology_fusion.ontology import OntologyBundle, release_bundle
from ontology_fusion.release_integrity import verify_release
from ontology_fusion.runtime import create_runtime
from ontology_fusion.temporal import EntityHistoryLimit, FactInput, FactSlot, Scope, iso

PROJECT = Path(__file__).resolve().parents[1]
SAMPLE = (PROJECT / "examples/submission/submission.md").read_text()
SCOPE = Scope("demo-tenant", "insurance", "submission-001")
BASE = "/knowledge/insurance/submissions/submission-001"
PATH = BASE + "/policy-questions"
TIMES = {"valid_at": "2026-08-01T00:00:00Z", "known_at": "2026-11-20T00:00:00Z"}
LIMIT = "What is the each-occurrence limit?"
ENDORSEMENT = "Endorsement E-01 increases the each occurrence limit to $3,000,000 USD effective 2026-07-01."


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("FUSION_ONTOLOGY_DIR", str(PROJECT / "ontology/baseline"))
    monkeypatch.setenv("FUSION_RECOVERY_PASSES", "0")
    runtime = create_runtime(PROJECT, tmp_path)
    runtime.local = False
    runtime.release_knowledge_base = "insurance"
    runtime.pipeline.clock = lambda: "2026-11-01T00:00:00Z"
    verifier = Mock()
    verifier.verify.return_value = demo_principal()
    with TestClient(create_app(runtime, verifier), headers={"Authorization": "Bearer fixture"}) as client:
        yield client, runtime, verifier
    runtime.pipeline.store.close()


def stage(client, source=SAMPLE):
    response = client.put(BASE + "/documents/submission-001", content=source.encode(),
                          headers={"content-type": "text/markdown"})
    response.raise_for_status()
    return response.json()


def approve(client, candidate):
    response = client.post(BASE + "/reviews/" + candidate["run_id"], json={
        "candidate_sha256": candidate["candidate_sha256"], "decision": "approve",
        "rationale": "Verified the source span and field binding in the fixture."})
    response.raise_for_status()


def ask(client, question=LIMIT, path=PATH, **changes):
    response = client.post(path, json={**TIMES, "question": question, **changes})
    response.raise_for_status()
    return response.json()


def test_reviewed_endorsement_historical_answers_and_spans(api):
    client, runtime, _ = api
    initial = stage(client)
    assert ask(client)["state"] == "missing_evidence"
    approve(client, initial)
    runtime.pipeline.clock = lambda: "2026-11-15T00:00:00Z"
    response = client.post(BASE + "/corrections", json={
        "original_run": initial["run_id"], "field_name": "eachOccurrenceLimit", "value": "3000000",
        "quote": ENDORSEMENT, "valid_from": "2026-07-01T00:00:00Z"})
    response.raise_for_status()
    assert ask(client)["value"]["value"] == "2000000"
    approve(client, response.json())
    before = runtime.pipeline.store.pending_outbox(SCOPE)
    for valid, known, value, quote in (
        (TIMES["valid_at"], "2026-11-14T23:59:59Z", "2000000", "Each Occurrence Limit: $2,000,000 USD"),
        ("2026-06-30T23:59:59Z", TIMES["known_at"], "2000000", "Each Occurrence Limit: $2,000,000 USD"),
        ("2026-07-01T00:00:00Z", "2026-11-15T00:00:00Z", "3000000", ENDORSEMENT),
    ):
        result = ask(client, valid_at=valid, known_at=known, policy_number="GL-2026-001")
        assert result["state"] == "answered"
        assert result["value"] == {"value": value, "datatype": "http://www.w3.org/2001/XMLSchema#decimal"}
        assert result["qualifiers"] == {"basis": "each-occurrence", "currency": "USD"}
        assert f"USD {value}" in result["answer"]
        assert (result["valid_at"], result["known_at"]) == (iso(valid), iso(known))
        assert result["scope"] == {"tenant_id": SCOPE.tenant_id, "knowledge_base_id": "insurance",
                                   "submission_id": SCOPE.submission_id}
        assert result["policy_number"] == "GL-2026-001"
        assert result["field"] == "eachOccurrenceLimit"
        assert result["ontology_sha256"] == initial["ontology_sha256"]
        assert [c["role"] for c in result["citations"]] == ["identity", "relationship", "answer"]
        versions = {f["version_id"]: f for f in client.get(BASE + "/facts", params={
            "valid_at": valid, "known_at": known}).json()["facts"]}
        for citation in result["citations"]:
            fact = versions[citation["version_id"]]
            assert citation["ontology_version"] == fact["ontology_version"] == result["ontology_version"]
            assert citation["slot"] == fact["slot"] and citation["revision"] == fact["revision"]
            source = citation["source"]
            assert source in fact["evidence"]
            assert source["source_kind"] == "document" and source["sha256"] == digest(SAMPLE.encode())
            start, end = map(int, source["locator"].removeprefix("markdown:char:").split("-"))
            assert SAMPLE[start:end] == source["quote"]
        assert result["citations"][-1]["source"]["quote"] == quote
    assert runtime.pipeline.store.pending_outbox(SCOPE) == before


def test_supported_fields_require_one_supported_question(api):
    client, _, _ = api
    approve(client, stage(client))
    for question, value in [
        ("policy number", "GL-2026-001"), ("Who is the named insured?", "Cedar Bridge Manufacturing LLC"),
        ("What is the coverage type?", "General Liability"), ("When does the policy start?", "2026-01-01"),
        ("When does the policy expire?", "2027-01-01"), ("Currency?", "USD"),
        ("What is the general aggregate limit?", "4000000"),
    ]:
        result = ask(client, question)
        assert result["state"] == "answered" and result["value"]["value"] == value
        assert result["citations"][-1]["role"] == "answer"

    ambiguous = ask(client, "What is the limit?")
    assert ambiguous["choices"] == ["each occurrence limit", "general aggregate limit"]
    assert ambiguous["state"] == "ambiguous" and ambiguous["value"] is None
    unsupported = ask(client, "What is the coverage type and the premium?")
    assert unsupported["state"] == "unsupported" and unsupported["citations"] == []
    for changes in ({"known_at": "2026-10-31T23:59:59Z"}, {"valid_at": "2027-01-01T00:00:00Z"},
                    {"policy_number": "absent"}, {"path": PATH.replace("submission-001", "another")}):
        result = ask(client, **changes)
        assert result["state"] == "missing_evidence" and result["value"] is None
        assert result["policy_number"] is None and not result["citations"]


def test_entitlements_checked_every_request(api):
    client, runtime, verifier = api
    approve(client, stage(client))
    assert ask(client)["state"] == "answered"
    with patch.object(runtime.pipeline.store, "as_of_predicates", side_effect=AssertionError("Read without grant")):
        for path, headers, status in (
            (PATH, {"Authorization": ""}, 401),
            (PATH.replace("insurance", "ungranted"), {}, 403),
        ):
            assert client.post(path, headers=headers, json={**TIMES, "question": LIMIT}).status_code == status
        verifier.verify.return_value = demo_principal().model_copy(update={"roles": frozenset({"Knowledge.Ingest"})})
        assert client.post(PATH, json={**TIMES, "question": LIMIT}).status_code == 403

    verifier.verify.return_value = demo_principal().model_copy(update={"tenant_id": "another-tenant"})
    result = ask(client)
    assert result["state"] == "missing_evidence" and "GL-2026-001" not in str(result)


def test_distinct_policy_roots_and_unlinked_coverage(api):
    client, runtime, _ = api
    approve(client, stage(client))
    store = runtime.pipeline.store
    facts = store.as_of(SCOPE, **TIMES)
    identity = next(f for f in facts if f.slot.predicate.endswith("/PolicyNumber"))
    another = FactInput(FactSlot("urn:fixture:another-policy", identity.slot.predicate),
                        {**identity.value, "value": "variant-policy"}, identity.valid_from, identity.valid_to,
                        identity.evidence, identity.ontology_version)
    store.commit(SCOPE, another, recorded_at=TIMES["known_at"], command_id="identity-variant", expected_revision=0)
    result = ask(client)
    assert result["state"] == "ambiguous" and not result["citations"]
    result = ask(client, policy_number="variant-policy")
    assert result["state"] == "missing_evidence" and not result["citations"]
    assert "2000000" not in str(result)
    assert ask(client, policy_number="GL-2026-001")["value"]["value"] == "2000000"

    relation = next(f for f in facts if f.slot.predicate.endswith("/HasCoverage"))
    edge = FactInput(FactSlot(relation.slot.subject, relation.slot.predicate, object_entity="urn:fixture:coverage-variant"),
                     "urn:fixture:coverage-variant", relation.valid_from, relation.valid_to, relation.evidence,
                     relation.ontology_version)
    store.commit(SCOPE, edge, recorded_at=TIMES["known_at"], command_id="relationship-variant", expected_revision=0)
    result = ask(client, policy_number="GL-2026-001")
    assert result["state"] == "ambiguous" and result["value"] is None and not result["citations"]


def test_full_iri_binding_and_request_boundaries(api):
    client, runtime, _ = api
    field = next(f for f in runtime.pipeline.bundle.profile.fields if f.name == "eachOccurrenceLimit")
    field.predicate = "https://another.example/EachOccurrenceLimit"
    with patch.object(runtime.pipeline.store, "as_of_predicates", side_effect=AssertionError("Unexpected canonical lookup")):
        assert ask(client)["state"] == "unsupported"
        for body in (
            {"question": LIMIT, "valid_at": TIMES["valid_at"]},
            {**TIMES, "question": LIMIT, "valid_at": "2026-08-01"},
            {**TIMES, "question": LIMIT, "tenant_id": "caller-chosen"},
            {**TIMES, "question": LIMIT, "use_web_iq": True},
            {**TIMES, "question": "a" * 257},
        ):
            assert client.post(PATH, json=body).status_code == 422


def test_bounded_lookup_and_historical_release_compatibility(api):
    client, runtime, _ = api
    approve(client, stage(client))
    store = runtime.pipeline.store
    original = store.as_of(SCOPE, **TIMES)
    predicates = ["https://example.org/insurance/" + term for term in
                  ("EachOccurrenceLimit", "HasCoverage", "PolicyNumber")]
    for predicate in predicates:
        historical = [replace(f, ontology_version="prior-release") if f.slot.predicate == predicate else f
                      for f in original if f.slot.predicate in predicates]
        with patch.object(store, "as_of_predicates", return_value=historical) as lookup:
            result = ask(client)
            lookup.assert_called_once_with(SCOPE, **{k: iso(v) for k, v in TIMES.items()}, predicates=predicates)
        assert result["state"] == "unsupported" and result["value"] is None and result["citations"] == []
    with patch.object(store, "as_of_predicates", side_effect=EntityHistoryLimit("internal")):
        response = client.post(PATH, json={**TIMES, "question": LIMIT})
    assert response.status_code == 422 and "internal" not in response.text


def test_qualifiers_and_datatype_constrain_answers(api):
    client, runtime, _ = api
    approve(client, stage(client))
    store = runtime.pipeline.store
    original = store.as_of(SCOPE, **TIMES)
    limit = next(f for f in original if f.slot.predicate.endswith("/EachOccurrenceLimit"))
    others = [f for f in original if f != limit]
    alternate = replace(limit, slot=replace(limit.slot, qualifiers={"currency": "CAD", "basis": "each-occurrence"}))
    for variants, expected in [
        ([limit, alternate], "ambiguous"),
        ([alternate], "missing_evidence"),
        ([replace(limit, value={**limit.value, "value": "unknown"})], "missing_evidence"),
    ]:
        with patch.object(store, "as_of_predicates", return_value=[*others, *variants]):
            result = ask(client)
        assert result["state"] == expected and result["value"] is None


@pytest.mark.parametrize("field_name,topic,qualifiers", [
    ("eachOccurrenceLimit", "each occurrence limit", {"basis": "general-aggregate", "currency": "USD"}),
    ("generalAggregateLimit", "general aggregate limit", {"basis": "each-occurrence", "currency": "USD"}),
    ("eachOccurrenceLimit", "each occurrence limit", {"basis": "each-occurrence"}),
    ("generalAggregateLimit", "general aggregate limit", {"basis": "general-aggregate", "currency": "CAD"}),
    ("eachOccurrenceLimit", "each occurrence limit", {"basis": "each-occurrence", "currency": "USD", "layer": "excess"}),
])
def test_reviewed_profile_must_support_the_meaning_of_the_question(api, tmp_path, field_name, topic, qualifiers):
    client, runtime, _ = api
    baseline = runtime.pipeline.bundle
    profile = baseline.profile.model_copy(deep=True, update={"version": "2.0.0"})
    currency = qualifiers.get("currency", "USD")
    for field in profile.fields:
        if "currency" in field.qualifiers:
            field.qualifiers["currency"] = currency
        if field.name == field_name:
            field.qualifiers = qualifiers
    candidate = OntologyBundle(baseline.ttl, profile)
    directory = tmp_path / "release"
    release_bundle(candidate, ReviewRecord(candidate_sha256=candidate.sha256, decision="approve",
                   rationale="Reviewed the changed qualified field binding."), demo_principal(), "insurance", directory, [])
    runtime.pipeline.bundle = OntologyBundle.load(directory)
    assert verify_release(directory, runtime.pipeline.bundle, SCOPE.tenant_id) == "insurance"
    expected = (PROJECT / "examples/submission/expected-fields.json").read_text().replace("USD", currency)
    runtime.pipeline.model = FixtureModel(json.loads(expected))
    approve(client, stage(client, SAMPLE.replace("USD", currency)))
    approved = client.get(BASE + "/facts", params=TIMES).json()["facts"]
    predicate = next(f.predicate for f in profile.fields if f.name == field_name)
    assert any(f["slot"]["predicate"] == predicate and f["slot"]["qualifiers"] == qualifiers for f in approved)
    result = ask(client, topic)
    assert result["state"] == "unsupported" and result["value"] is None and not result["citations"]
    assert topic not in result["choices"] and topic not in ask(client, "What is the limit?")["choices"]
    assert ask(client, "policy number")["state"] == "answered"
