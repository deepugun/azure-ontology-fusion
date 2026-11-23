import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from ontology_fusion.api import create_app
from ontology_fusion.contracts import ReviewRecord, digest
from ontology_fusion.evidence_api import MAX_MARKDOWN_CHARS, MAX_QUOTE_CHARS
from ontology_fusion.auth import demo_principal
from ontology_fusion.pipeline import scope_prefix
from ontology_fusion.runtime import create_runtime
from ontology_fusion.temporal import Scope


ROOT = Path(__file__).resolve().parents[1]
BASE = "/knowledge/insurance/submissions/submission-001"
SCOPE = Scope("demo-tenant", "insurance", "submission-001")
SAMPLE = ROOT / "examples/submission"


@pytest.fixture
def setup_api(tmp_path):
    rt = create_runtime(ROOT, tmp_path)
    rt.local = False
    rt.release_knowledge_base = "insurance"
    verifier = Mock()
    who = demo_principal()
    verifier.verify.return_value = who
    markdown = "🗂️ e\u0301 — source\r\n" + (SAMPLE / "submission.md").read_text()
    try:
        with TestClient(create_app(rt, verifier), headers={"Authorization": "Bearer test"}) as client:
            staged = client.put(BASE + "/documents/policy", content=markdown.encode(), headers={"Content-Type": "text/markdown"})
            assert staged.status_code == 202, staged.text
            candidate = staged.json()
            url = f"{BASE}/reviews/{candidate['run_id']}/evidence/0/0"
            yield client, rt.pipeline, verifier, candidate, markdown, url
    finally:
        rt.pipeline.store.close()


def pin(candidate):
    return {"candidate_sha256": candidate["candidate_sha256"]}


def replace_candidate(pipe, candidate):
    # Exercise independent integrity checks even when the stored record and caller agree on its digest.
    base = pipe.archive.root / scope_prefix(SCOPE) / "runs" / candidate["run_id"]
    candidate.pop("candidate_sha256")
    candidate["candidate_sha256"] = digest(candidate)
    (base / "candidate.json").write_text(json.dumps(candidate))
    return base


def test_versioned_citation_is_exact_and_read_only(setup_api, monkeypatch):
    client, pipe, verifier, candidate, markdown, url = setup_api
    verifier.verify.return_value = demo_principal().model_copy(update={"roles": frozenset({"Knowledge.Read"})})
    archive_read = Mock(wraps=pipe.archive.read)
    monkeypatch.setattr(pipe.archive, "read", archive_read)
    response = client.get(url, params=pin(candidate) | {"context_chars": 12})
    assert response.status_code == 200, response.text
    result = response.json()
    item = candidate["facts"][0]["evidence"][0]
    start = markdown.index(item["quote"])
    end = start + len(item["quote"])
    assert start != len(markdown[:start].encode())
    assert result == {
        "run_id": candidate["run_id"], **pin(candidate), "document_id": "policy",
        "source_sha256": digest(markdown.encode()), "markdown_sha256": item["sha256"],
        "fact_index": 0, "evidence_index": 0, "quote": item["quote"], "locator": f"markdown:char:{start}-{end}",
        "start": start, "end": end, "window_start": start - 12, "window_end": end + 12,
        "excerpt": markdown[start - 12:end + 12],
    }
    base = f"{scope_prefix(SCOPE)}/runs/{candidate['run_id']}"
    assert [c.args[0] for c in archive_read.call_args_list] == [base + "/candidate.json", base + "/raw/content.md"]
    assert pipe.store.history(SCOPE) == []
    zero = client.get(url, params=pin(candidate) | {"context_chars": 0}).json()
    assert zero["excerpt"] == zero["quote"]


def test_requires_the_version_an_authorized_reader_can_see(setup_api, monkeypatch):
    client, pipe, verifier, candidate, _, url = setup_api
    read = Mock(wraps=pipe.archive.read)
    monkeypatch.setattr(pipe.archive, "read", read)
    assert client.get(url, headers={"Authorization": ""}, params=pin(candidate)).status_code == 401
    assert client.get(url.replace("/insurance/", "/other/"), params=pin(candidate)).status_code == 403
    verifier.verify.return_value = demo_principal().model_copy(update={"roles": frozenset({"Knowledge.Ingest"})})
    assert client.get(url, params=pin(candidate)).status_code == 403
    read.assert_not_called()
    verifier.verify.return_value = demo_principal().model_copy(update={"tenant_id": "tenant-two"})
    assert client.get(url, params=pin(candidate)).status_code == 404
    verifier.verify.return_value = demo_principal()
    assert client.get(url.replace("submission-001", "different"), params=pin(candidate)).status_code == 404
    assert client.get(url, params={"candidate_sha256": "0" * 64}).status_code == 409
    assert client.get(url, params={"candidate_sha256": "oops"}).status_code == 422
    assert client.get(url).status_code == 422
    assert client.get(url, params=pin(candidate) | {"archive_key": "different"}).status_code == 422
    assert client.get(url, params=pin(candidate) | {"context_chars": 201}).status_code == 422
    assert client.get(url.replace("/0/0", "/-1/0"), params=pin(candidate)).status_code == 422
    assert client.get(url.replace("/0/0", "/999/0"), params=pin(candidate)).status_code == 404
    assert client.get(url.replace("/0/0", "/0/999"), params=pin(candidate)).status_code == 404
    assert all(c.args[0].endswith("/candidate.json") for c in read.call_args_list)


@pytest.mark.parametrize(("field", "value", "status"), [
    ("source_kind", "fabric", 422), ("source_id", "different-document", 409), ("sha256", "0" * 64, 409),
    ("locator", "markdown:char:1-2", 409), ("locator", "markdown:char:99-1", 409),
    ("locator", "https://example.test/document", 409), ("quote", "altered", 409),
])
def test_rejects_corrupt_or_unsupported_evidence(setup_api, field, value, status):
    client, pipe, _, candidate, _, url = setup_api
    item = candidate["facts"][0]["evidence"][0]
    item[field] = ("x" * len(item["quote"])) if field == "quote" else value
    replace_candidate(pipe, candidate)
    assert client.get(url, params=pin(candidate)).status_code == status


def test_mismatched_archive_and_file_redirect_never_return_content(setup_api, monkeypatch):
    client, pipe, _, candidate, _, url = setup_api
    key = pipe.archive.root / candidate["markdown_key"]
    key.write_bytes(b"DIFFERENT_PRIVATE_MARKDOWN")
    response = client.get(url, params=pin(candidate))
    assert response.status_code == 409
    assert "DIFFERENT_PRIVATE_MARKDOWN" not in response.text
    key.unlink()
    assert client.get(url, params=pin(candidate)).status_code == 409
    candidate["markdown_key"] = "tenants/other-tenant/secret.md"
    replace_candidate(pipe, candidate)
    read = Mock(wraps=pipe.archive.read)
    monkeypatch.setattr(pipe.archive, "read", read)
    assert client.get(url, params=pin(candidate)).status_code == 409
    assert read.call_count == 1


def test_enforces_source_quote_and_excerpt_bounds(setup_api):
    client, pipe, _, candidate, _, url = setup_api
    item = candidate["facts"][0]["evidence"][0]
    for markdown, quote, expected in (
        ("z" * (MAX_MARKDOWN_CHARS + 1), "z", 422),
        ("z" * (MAX_QUOTE_CHARS + 2), "z" * (MAX_QUOTE_CHARS + 1), 422),
        ("short", "short", 422), ("short.", "short", 200),
    ):
        item.update(sha256=digest(markdown.encode()), quote=quote, locator=f"markdown:char:0-{len(quote)}")
        candidate["markdown_sha256"] = item["sha256"]
        base = replace_candidate(pipe, candidate)
        (base / "raw/content.md").write_bytes(markdown.encode())
        response = client.get(url, params=pin(candidate) | {"context_chars": 200})
        assert response.status_code == expected
        if expected == 200:
            assert response.json()["excerpt"] == quote


def test_declines_real_correction_and_fabric_runs(setup_api):
    client, pipe, _, original, _, _ = setup_api
    who = demo_principal()
    pipe.approve(who, "insurance", "submission-001", original["run_id"],
                 ReviewRecord(**pin(original), decision="approve", rationale="Reviewed original fixture evidence."))
    correction = pipe.stage_correction(
        who, "insurance", "submission-001", original["run_id"], "eachOccurrenceLimit", "3000000",
        "Endorsement E-01 increases the each occurrence limit to $3,000,000 USD effective 2026-07-01.",
        "2026-07-01T00:00:00Z",
    )
    fabric = pipe.stage_fabric(who, "insurance", "submission-001",
                               json.loads((SAMPLE / "fabric-snapshot.json").read_text()),
                               json.loads((ROOT / "ontology/baseline/fabric-bindings.json").read_text()))
    for candidate in (correction, fabric):
        url = f"{BASE}/reviews/{candidate['run_id']}/evidence/0/0"
        assert client.get(url, params=pin(candidate)).status_code == 422


@pytest.mark.parametrize(("missing_suffix", "status"), [("/candidate.json", 404), ("/raw/content.md", 409)])
def test_azure_missing_artifact_status(setup_api, monkeypatch, missing_suffix, status):
    from azure.core.exceptions import ResourceNotFoundError

    client, pipe, _, candidate, _, url = setup_api
    original_read = pipe.archive.read

    def read(key):
        if key.endswith(missing_suffix):
            raise ResourceNotFoundError("Synthetic missing blob")
        return original_read(key)

    monkeypatch.setattr(pipe.archive, "read", read)
    response = client.get(url, params=pin(candidate))
    assert response.status_code == status
    assert "Synthetic missing blob" not in response.text
