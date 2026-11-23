import json
from unittest.mock import Mock

import pytest

from ontology_fusion.auth import demo_principal
from ontology_fusion.contracts import digest
from ontology_fusion.temporal import Scope

import test_guideline_decisions as decisions


guideline_app = decisions.app
BASE = decisions.BASE + "/patterns/gl-minimum-limit"
SCOPE = Scope("demo-tenant", "insurance", "submission-001")
RATIONALE = "Retain this bounded historical comparison as a reviewer reference."


def attest(client, guideline=None, *, known="2026-11-05T00:00:00Z", rationale=decisions.RATIONALE):
    query = {**decisions.QUERY, "known_at": known}
    if guideline is None:
        body = decisions.reviewed_request(client, query)
    else:
        times = {key: query[key] for key in ("valid_at", "known_at")}
        report = client.post(decisions.BASE + "/assessments/gl-guidelines/" + guideline, json=times).json()
        body = {**query, "guideline_sha256": guideline, "expected_rule_sha256": report["rule_sha256"],
                "expected_basis_sha256": report["basis_sha256"]}
    response = client.post(decisions.DECISIONS, json=body | {"rationale": rationale})
    response.raise_for_status()
    return response.json()["decision_sha256"]


@pytest.fixture
def pattern(guideline_app):
    client, runtime, verifier, original = guideline_app
    guideline = decisions.publish_guideline(client, runtime)
    runtime.pipeline.clock = lambda: "2026-11-10T00:00:00Z"
    first = attest(client, guideline)
    runtime.pipeline.clock = lambda: "2026-11-15T00:00:00Z"
    corrected = client.post(decisions.BASE + "/corrections", json={
        "original_run": original["run_id"], "field_name": "eachOccurrenceLimit", "value": "3000000",
        "quote": decisions.ENDORSEMENT, "valid_from": "2026-07-01T00:00:00Z"}).json()
    decisions.approve(client, corrected)
    second = attest(client, guideline, known="2026-11-15T00:00:00Z")
    return client, runtime.pipeline, verifier, [first, second], guideline


def preview(client, pins):
    return client.post(BASE + "/preview", json={"decision_sha256s": pins})


def review(client, sha, pins, disposition="accept", rationale=RATIONALE):
    return client.post(BASE + "/" + sha + "/review", json={
        "decision_sha256s": pins, "disposition": disposition, "rationale": rationale})


def test_deterministic_preview_replays_distinct_bases_and_omits_source_content(pattern, monkeypatch):
    client, pipe, verifier, pins, guideline = pattern
    verifier.verify.return_value = demo_principal().model_copy(update={"roles": frozenset({"Knowledge.Read", "Fact.Approver"})})
    write = Mock(side_effect=AssertionError("preview attempted to persist data"))
    monkeypatch.setattr(pipe.archive, "put_immutable", write)
    response = preview(client, pins)
    assert response.status_code == 200, response.text
    candidate = response.json()
    assert candidate == preview(client, list(reversed(pins))).json()
    summary = candidate["summary"]
    assert candidate["candidate_sha256"] == digest(summary)
    assert summary["authority"] == "steward_catalog" and summary["rule_family"] == "gl-each-occurrence-minimum/v2"
    assert summary["meets_minimum_count"] == summary["below_minimum_count"] == 1
    supports = summary["supporting_decisions"]
    assert [item["decision_sha256"] for item in supports] == sorted(pins)
    assert {item["guideline_sha256"] for item in supports} == {guideline}
    assert len({item["limit_evidence_basis_sha256"] for item in supports}) == 2
    for private in (decisions.ENDORSEMENT, decisions.RATIONALE, '"quote"', '"locator"', '"inputs"'):
        assert private not in response.text
    write.assert_not_called()


@pytest.mark.parametrize("disposition", ["accept", "reject"])
def test_reviewer_disposition_first_write_replays_and_preserves_canonical_state(pattern, disposition, monkeypatch):
    client, pipe, _, pins, _ = pattern
    sha = preview(client, pins).json()["candidate_sha256"]
    original_facts = pipe.store.history(SCOPE)
    monkeypatch.setattr(pipe.store, "commit_many", Mock(side_effect=AssertionError("pattern wrote facts")))
    assert client.get(BASE + "/" + sha + "/review").status_code == 404
    response = review(client, sha, pins, disposition)
    assert response.status_code == 201, response.text
    stored = response.json()
    assert stored["review_sha256"] == digest(stored["review"])
    assert stored["review"]["disposition"] == disposition and stored["review"]["rationale"] == RATIONALE
    assert stored["review"]["reviewer"] == demo_principal().subject_id
    pipe.clock = lambda: "2026-11-20T00:00:00Z"
    assert review(client, sha, list(reversed(pins)), disposition).json() == stored
    assert client.get(BASE + "/" + sha + "/review").json() == stored
    assert review(client, sha, pins, "reject" if disposition == "accept" else "accept").status_code == 409
    assert review(client, sha, pins, disposition, "A materially different review rationale.").status_code == 409
    assert pipe.store.history(SCOPE) == original_facts
    pipe.store.commit_many.assert_not_called()
    key = next(pipe.archive.root.rglob("patterns/gl-minimum-limit/reviews/" + sha + ".json"))
    changed = json.loads(key.read_bytes())
    changed["review"]["rationale"] = "Corrupted archive record."
    key.write_text(json.dumps(changed))
    assert client.get(BASE + "/" + sha + "/review").status_code == 409


def test_rejects_duplicate_receipts_repeated_evidence_and_mixed_authority(pattern):
    client, _, _, pins, guideline = pattern
    assert preview(client, [pins[0], pins[0]]).status_code == 422
    assert preview(client, pins[:1]).status_code == 422
    assert preview(client, [f"{n:064x}" for n in range(9)]).status_code == 422
    repeated = attest(client, guideline, known="2026-11-07T00:00:00Z", rationale="Another review of the same limit evidence.")
    assert repeated != pins[0]
    assert preview(client, [pins[0], repeated]).status_code == 409
    supplied = attest(client, known="2026-11-15T00:00:00Z")
    assert preview(client, [pins[0], supplied]).status_code == 409
    what_if = preview(client, [attest(client), supplied]).json()["summary"]
    assert what_if["authority"] == "caller_what_if"
    assert all(s["guideline_sha256"] is None for s in what_if["supporting_decisions"])


def test_enforces_exact_pins_visible_scope_and_authorized_roles_before_reading(pattern, monkeypatch):
    client, pipe, verifier, pins, _ = pattern
    sha = preview(client, pins).json()["candidate_sha256"]
    assert review(client, "0" * 64, pins).status_code == 409
    assert preview(client, [pins[0], "0" * 64]).status_code == 404
    other = BASE.replace("submission-001", "other-submission")
    assert client.post(other + "/preview", json={"decision_sha256s": pins}).status_code == 404
    read = Mock(side_effect=AssertionError("unauthorized artifact read"))
    monkeypatch.setattr(pipe.archive, "read", read)
    who = demo_principal()
    for roles in ({"Knowledge.Read"}, {"Fact.Approver"}, {"Ontology.Steward"}):
        verifier.verify.return_value = who.model_copy(update={"roles": frozenset(roles)})
        assert preview(client, pins).status_code == 403
        assert client.get(BASE + "/" + sha + "/review").status_code == 403
    verifier.verify.return_value = who.model_copy(update={"roles": frozenset({"Knowledge.Read", "Fact.Approver"})})
    assert review(client, sha, pins).status_code == 403
    read.assert_not_called()


def test_review_replays_source_receipts_and_refuses_unverifiable_or_tampered_sources(pattern):
    client, pipe, _, pins, _ = pattern
    sha = preview(client, pins).json()["candidate_sha256"]
    stored = next(pipe.archive.root.rglob("decisions/gl-minimum-limit/receipts/" + pins[0] + ".json"))
    raw = json.loads(stored.read_bytes())
    raw["decision"]["rationale"] = "Corrupted decision reasoning."
    stored.write_text(json.dumps(raw))
    assert review(client, sha, pins).status_code == 409
    assert not list(pipe.archive.root.rglob("patterns/gl-minimum-limit/reviews/*.json"))


def test_ambiguous_write_recovers_first_stored_receipt_and_review_cannot_predate_sources(pattern, monkeypatch):
    client, pipe, _, pins, _ = pattern
    sha = preview(client, pins).json()["candidate_sha256"]
    pipe.clock = lambda: "2026-11-14T00:00:00Z"
    assert review(client, sha, pins).status_code == 409
    pipe.clock = lambda: "2026-11-16T00:00:00Z"
    put = pipe.archive.put_immutable

    def write_then_timeout(key, data, content_type):
        put(key, data, content_type)
        raise TimeoutError("reply lost after durable write")

    monkeypatch.setattr(pipe.archive, "put_immutable", write_then_timeout)
    response = review(client, sha, pins)
    assert response.status_code == 201, response.text
    assert response.json() == client.get(BASE + "/" + sha + "/review").json()
