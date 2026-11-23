import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from ontology_fusion.api import create_app
from ontology_fusion.auth import demo_principal
from ontology_fusion.contracts import ReviewRecord, digest
from ontology_fusion.runtime import create_runtime

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "examples/submission/submission.md").read_bytes()
BASE = "/knowledge/insurance/submissions/submission-001"
URL = BASE + "/package/check"


@pytest.fixture
def package_api(tmp_path):
    runtime = create_runtime(ROOT, tmp_path)
    runtime.local = False
    runtime.release_knowledge_base = "insurance"
    verifier = Mock()
    verifier.verify.return_value = demo_principal()
    try:
        with TestClient(create_app(runtime, verifier), headers={"Authorization": "Bearer test"}) as client:
            response = client.put(BASE + "/documents/policy", content=SOURCE, headers={"Content-Type": "text/markdown"})
            assert response.status_code == 202
            yield client, runtime.pipeline, verifier, response.json()
    finally:
        runtime.pipeline.store.close()


def receipt(candidate):
    return {key: candidate[key] for key in ("run_id", "candidate_sha256")}


def check(client, *items, url=URL):
    return client.post(url, json={"checklist": list(items)})


def test_archived_source_satisfies_only_explicit_receipted_items(package_api, monkeypatch):
    client, pipe, _, candidate = package_api
    item = {"document_id": "policy", "receipt": receipt(candidate), "expected_source_sha256": digest(SOURCE)}
    monkeypatch.setattr(pipe.archive, "put_immutable", Mock(side_effect=AssertionError("checks cannot write")))
    assert check(client, item).json() == {
        "outcome": "all_listed_sources_verified", "items": [{
            "document_id": "policy", "status": "verified", "fields": [], "evidence": {
                **receipt(candidate), "source_sha256": digest(SOURCE), "staging_status": "review_required"}}]}
    result = check(client, item, {"document_id": "endorsement"}).json()
    assert result["outcome"] == "listed_sources_unverified"
    assert [row["status"] for row in result["items"]] == ["verified", "no_receipt"]
    assert result["items"][1]["evidence"] is None
    assert check(client, {"document_id": "policy"}).json()["items"][0]["status"] == "no_receipt"


def test_blocked_extraction_verifies_only_archived_file_receipt(package_api):
    client, _, _, _ = package_api
    response = client.put(BASE + "/documents/policy-fragment", content=b"Some fields missing.",
                          headers={"Content-Type": "text/markdown"})
    candidate = response.json()
    assert response.status_code == 202 and candidate["status"] == "blocked"
    result = check(client, {"document_id": "policy-fragment", "receipt": receipt(candidate)}).json()
    assert result["outcome"] == "all_listed_sources_verified"
    assert result["items"][0]["evidence"]["staging_status"] == "blocked"


def test_substituted_id_digest_or_source_fails_without_disclosing_archive_details(package_api):
    client, pipe, _, candidate = package_api
    item = {"document_id": "policy", "receipt": receipt(candidate)}
    for bad in (item | {"document_id": "invented"},
                item | {"receipt": receipt(candidate) | {"candidate_sha256": "0" * 64}},
                item | {"expected_source_sha256": "0" * 64}):
        row = check(client, bad).json()["items"][0]
        assert row == {"document_id": bad["document_id"], "status": "mismatch", "fields": [], "evidence": None}
    raw = (pipe.archive.root / candidate["markdown_key"]).with_name("source")
    raw.write_bytes(b"private alternate content")
    response = check(client, item)
    assert response.json()["items"][0]["status"] == "mismatch"
    assert "private alternate" not in response.text
    raw.unlink()
    assert check(client, item).json()["items"][0]["status"] == "unreadable"


def test_distinguishes_unknown_run_from_unreadable_storage_and_checks_auth_first(package_api, monkeypatch):
    client, pipe, verifier, candidate = package_api
    item = {"document_id": "policy", "receipt": receipt(candidate)}
    wrong_scope = URL.replace("submission-001", "other-submission")
    for row in (check(client, item, url=wrong_scope).json()["items"][0],
                check(client, item | {"receipt": receipt(candidate) | {"run_id": "0" * 64}}).json()["items"][0]):
        assert row == {"document_id": "policy", "status": "unknown_run", "fields": [], "evidence": None}
    verifier.verify.return_value = demo_principal().model_copy(update={"tenant_id": "other-tenant"})
    assert check(client, item).json()["items"][0]["status"] == "unknown_run"
    read = Mock(side_effect=PermissionError("private blob account details"))
    monkeypatch.setattr(pipe.archive, "read", read)
    verifier.verify.return_value = demo_principal()
    response = check(client, item)
    assert response.json()["items"][0]["status"] == "unreadable"
    assert "private blob" not in response.text
    read.reset_mock()
    assert check(client, item, url=URL.replace("/insurance/", "/other/")).status_code == 403
    verifier.verify.return_value = demo_principal().model_copy(update={"roles": frozenset()})
    assert check(client, item).status_code == 403
    read.assert_not_called()


def test_correction_receipt_is_not_an_original_document(package_api):
    client, pipe, _, original = package_api
    pipe.approve(demo_principal(), "insurance", "submission-001", original["run_id"], ReviewRecord(
        candidate_sha256=original["candidate_sha256"], decision="approve", rationale="Verified original fixture."))
    correction = pipe.stage_correction(
        demo_principal(), "insurance", "submission-001", original["run_id"], "eachOccurrenceLimit", "3000000",
        "Endorsement E-01 increases the each occurrence limit to $3,000,000 USD effective 2026-07-01.",
        "2026-07-01T00:00:00Z")
    assert check(client, {"document_id": "policy", "receipt": receipt(correction)}).json()["items"][0]["status"] == "mismatch"


@pytest.mark.parametrize("items", [
    [], [{"document_id": f"item-{i}"} for i in range(17)],
    [{"document_id": "one"}, {"document_id": "one"}],
    [{"document_id": "../secret"}], [{"document_id": "x", "receipt": {"run_id": "0" * 64}}],
    [{"document_id": "x", "source_path": "/secret"}],
])
def test_bounds_and_shapes_are_checked_before_artifact_reads(package_api, monkeypatch, items):
    client, pipe, _, _ = package_api
    read = Mock(side_effect=AssertionError("invalid request must not read the archive"))
    monkeypatch.setattr(pipe.archive, "read", read)
    assert check(client, *items).status_code == 422
    read.assert_not_called()


PREDICATE = "https://example.org/insurance/EachOccurrenceLimit"


def test_selected_predicate_evidence_verifies_exact_offsets_and_expected_value(package_api):
    client, _, _, _ = package_api
    raw = "🧾 e\u0301\r\n".encode() + SOURCE
    candidate = client.put(BASE + "/documents/form", content=raw, headers={"Content-Type": "text/markdown"}).json()
    item = {"document_id": "form", "receipt": receipt(candidate), "required_fields": [
        {"predicate": PREDICATE, "expected_value": "2000000"}]}
    response = check(client, item).json()
    assert response["outcome"] == "all_listed_sources_verified"
    field = response["items"][0]["fields"][0]
    assert field["status"] == "verified"
    span = field["span"]
    assert span["value"] == "2000000" and raw.decode()[span["start"]:span["end"]] == span["quote"]
    assert span["markdown_sha256"] == digest(raw)
    url = (f"{BASE}/reviews/{candidate['run_id']}/evidence/{span['fact_index']}/{span['evidence_index']}")
    assert client.get(url, params={"candidate_sha256": candidate["candidate_sha256"]}).json()["quote"] == span["quote"]
    item["required_fields"][0]["expected_value"] = "3000000"
    item["required_fields"].append({"predicate": "urn:unobserved"})
    response = check(client, item).json()
    assert response["outcome"] == "required_evidence_unverified"
    assert [f["status"] for f in response["items"][0]["fields"]] == ["value_mismatch", "not_observed"]


def test_missing_or_tampered_markdown_never_verifies_required_evidence(package_api):
    client, pipe, _, candidate = package_api
    item = {"document_id": "policy", "receipt": receipt(candidate), "required_fields": [{"predicate": PREDICATE}]}
    md = pipe.archive.root / candidate["markdown_key"]
    md.write_bytes(b"private altered content")
    response = check(client, item)
    assert response.json()["outcome"] == "required_evidence_unverified"
    assert response.json()["items"][0]["fields"][0] == {"predicate": PREDICATE, "status": "invalid_evidence", "span": None}
    assert "private altered" not in response.text
    md.unlink()
    assert check(client, item).json()["items"][0]["fields"][0]["status"] == "unreadable"


def test_document_visibility_precedes_reads_and_conceals_unlisted_candidate(package_api, monkeypatch, tmp_path):
    client, pipe, verifier, _ = package_api
    tenant = "11111111-1111-1111-1111-111111111111"
    reader = "22222222-2222-2222-2222-222222222222"
    verifier.verify.return_value = demo_principal().model_copy(update={"tenant_id": tenant, "subject_id": reader})
    path = tmp_path / "policy.json"
    policy = {"version": 1, "submissions": [{"tenant_id": tenant, "knowledge_base": "insurance",
                                            "submission_id": "submission-001", "documents": {"policy": [reader]}}]}
    staged = client.put(BASE + "/documents/legacy", content=SOURCE, headers={"Content-Type": "text/markdown"}).json()
    path.write_text(json.dumps(policy))
    monkeypatch.setenv("FUSION_DOCUMENT_ACCESS_FILE", str(path))
    read = Mock(wraps=pipe.archive.read)
    monkeypatch.setattr(pipe.archive, "read", read)
    assert check(client, {"document_id": "legacy", "receipt": receipt(staged)}).status_code == 403
    read.assert_not_called()
    item = {"document_id": "policy", "receipt": receipt(staged)}
    unknown = item | {"receipt": receipt(staged) | {"run_id": "0" * 64}}
    assert check(client, item).json() == check(client, unknown).json()
    assert all(c.args[0].endswith("/candidate.json") for c in read.call_args_list)
    policy["submissions"][0]["documents"]["restricted"] = []
    path.write_text(json.dumps(policy))
    read.reset_mock()
    assert check(client, item).status_code == 403
    read.assert_not_called()


@pytest.mark.parametrize(("mutation", "expected"), [("shifted_span", "invalid_evidence"), ("duplicate", "ambiguous")])
def test_pinned_candidate_still_requires_an_unambiguous_matching_source_span(package_api, mutation, expected):
    client, pipe, _, original = package_api
    path = (pipe.archive.root / original["markdown_key"]).parents[1] / "candidate.json"
    candidate = json.loads(path.read_bytes())
    fact = next(f for f in candidate["facts"] if f["slot"]["predicate"] == PREDICATE)
    if mutation == "shifted_span":
        fact["evidence"][0]["locator"] = "markdown:char:0-3"
        fact["evidence"][0]["quote"] = "bad"
    else:
        candidate["facts"].append(fact)
    candidate.pop("candidate_sha256")
    candidate["candidate_sha256"] = digest(candidate)
    path.write_text(json.dumps(candidate))
    item = {"document_id": "policy", "receipt": receipt(candidate), "required_fields": [{"predicate": PREDICATE}]}
    response = check(client, item).json()
    assert response["outcome"] == "required_evidence_unverified"
    assert response["items"][0]["fields"] == [{"predicate": PREDICATE, "status": expected, "span": None}]
