"""Application-boundary grants use verified Entra identities and the current local policy."""
import asyncio
import json
from unittest.mock import Mock, patch

import pytest
from fastapi.testclient import TestClient
from mcp.shared.memory import create_connected_server_and_client_session

import test_application as application
from ontology_fusion.api import create_app
from ontology_fusion.document_visibility import load_document_access
from ontology_fusion.mcp_server import EntraMCPVerifier, build_server
from ontology_fusion.runtime import create_runtime
from scripts.check_azure_readiness import check_settings


TENANT = application.AuthenticationTests.TENANT
READER_A = application.AuthenticationTests.OID
READER_B = "33333333-3333-3333-3333-333333333333"
BASE = "/knowledge/insurance/submissions/submission-001"
FULL = ["Knowledge.Ingest", "Knowledge.Read", "Fact.Approver"]
SOURCE = (application.SAMPLE / "submission.md").read_bytes()
SOURCES = {"doc-a": SOURCE, "doc-b": b"Restricted reviewer attachment.\n" + SOURCE}
TIMES = {"valid_at": "2026-08-01T00:00:00Z", "known_at": "2026-11-20T00:00:00Z"}


def policy():
    return {"version": 1, "submissions": [{
        "tenant_id": TENANT, "knowledge_base": "insurance", "submission_id": "submission-001",
        "submission_readers": [READER_B], "documents": {"doc-a": [READER_A, READER_B], "doc-b": [READER_B]},
    }]}


def publish(path, value):
    staging = path.with_suffix(".new")
    staging.write_text(json.dumps(value), encoding="utf-8")
    staging.replace(path)


@pytest.fixture
def environment(tmp_path, monkeypatch):
    path = tmp_path / "policy.json"
    publish(path, policy())
    monkeypatch.setenv("FUSION_DOCUMENT_ACCESS_FILE", str(path))
    rt = create_runtime(application.PROJECT, tmp_path / "data")
    rt.local = False  # Verify real signed tokens with local storage and fixture model.
    rt.release_knowledge_base = "insurance"
    rt.pipeline.clock = lambda: "2026-11-01T00:00:00Z"
    auth = application.AuthenticationTests()
    auth.setUpClass()
    verifier = auth.verifier({READER_A: ["insurance"], READER_B: ["insurance"]})

    def headers(oid, roles=FULL):
        return {"Authorization": "Bearer " + auth.token(oid=oid, roles=roles)}

    try:
        with TestClient(create_app(rt, verifier=verifier)) as client:
            staged = {}
            for doc in ("doc-a", "doc-b"):
                result = client.put(BASE + "/documents/" + doc, content=SOURCES[doc],
                                    headers=headers(READER_B) | {"Content-Type": "text/markdown"})
                assert result.status_code == 202, result.text
                staged[doc] = result.json()
            candidate = staged["doc-a"]
            review = {"candidate_sha256": candidate["candidate_sha256"], "decision": "approve", "rationale": "Verified source."}
            receipt = client.post(BASE + "/reviews/" + candidate["run_id"], json=review, headers=headers(READER_B))
            assert receipt.status_code == 200, receipt.text
            yield path, rt, client, headers, staged, verifier
    finally:
        rt.pipeline.store.close()


def citation(client, headers, candidate, *, run_id=None, pin=None):
    run = run_id or candidate["run_id"]
    return client.get(f"{BASE}/reviews/{run}/evidence/0/0", headers=headers,
                      params={"candidate_sha256": pin or candidate["candidate_sha256"]})


def test_partial_reader_can_verify_only_one_source_and_cannot_discover_private_runs(environment, monkeypatch):
    path, rt, client, headers, staged, _ = environment
    limited = headers(READER_A)
    full = headers(READER_B)
    doc_a, doc_b = staged.values()
    visible = citation(client, limited, doc_a)
    assert visible.json()["document_id"] == "doc-a"
    assert visible.headers["cache-control"] == "private, no-store"
    assert citation(client, full, doc_b).json()["document_id"] == "doc-b"
    read = Mock(wraps=rt.pipeline.archive.read)
    monkeypatch.setattr(rt.pipeline.archive, "read", read)
    denied = citation(client, limited, doc_b, pin="0" * 64)
    missing = citation(client, limited, doc_b, run_id="0" * 64)
    assert denied.headers["cache-control"] == "private, no-store"
    assert (denied.status_code, denied.json()) == (missing.status_code, missing.json()) == (
        404, {"detail": "The extraction run was not found."})
    assert all(call.args[0].endswith("/candidate.json") for call in read.call_args_list)
    assert citation(client, headers(READER_B, ["Knowledge.Ingest"]), doc_a).status_code == 403
    assert citation(client, {}, doc_a).status_code == 401
    assert client.get(BASE + "/reviews/" + doc_a["run_id"], headers=limited).status_code == 403
    # Removing a document entry cannot promote a citation-only reader to mixed outputs.
    reduced = policy()
    del reduced["submissions"][0]["documents"]["doc-b"]
    publish(path, reduced)
    assert client.get(BASE + "/graph", headers=limited, params=TIMES).status_code == 403


def test_aggregate_permissions_cover_cache_replay_mutations_and_revocation(environment, monkeypatch):
    path, rt, client, headers, staged, _ = environment
    limited, full = headers(READER_A), headers(READER_B)
    doc_a, doc_b = staged.values()
    question = application.request().model_dump(mode="json")
    public = BASE + "/reviews/" + doc_a["run_id"]
    private = BASE + "/reviews/" + doc_b["run_id"]
    assert client.get(BASE + "/graph", params=TIMES, headers=full).status_code == 200
    assert client.get(private, headers=full).status_code == 200
    cached = client.put(BASE + "/documents/doc-b", content=SOURCES["doc-b"], headers=full | {"Content-Type": "text/markdown"})
    assert cached.status_code == 202 and cached.json()["run_id"] == doc_b["run_id"]
    assert client.put(BASE + "/documents/unknown", content=SOURCE, headers=full).status_code == 403
    assert client.put(BASE + "/documents/doc-a", content=SOURCE, headers=headers(READER_B, ["Knowledge.Read"])).status_code == 403
    assert client.get(BASE.replace("submission-001", "unlisted") + "/graph", params=TIMES, headers=full).status_code == 403
    assert client.get(BASE.replace("/insurance/", "/other/") + "/graph", params=TIMES, headers=full).status_code == 403
    iq = Mock(side_effect=AssertionError("unauthorized chat must not construct providers"))
    monkeypatch.setattr(rt, "iq_clients", iq)
    read = Mock(wraps=rt.pipeline.archive.read)
    monkeypatch.setattr(rt.pipeline.archive, "read", read)

    def check_denied(identity):
        assert client.get(private, headers=identity).status_code == 403
        assert client.get(public, headers=identity).status_code == 403
        assert client.get(BASE + "/graph/snapshot", params=TIMES, headers=identity).status_code == 403
        assert client.put(BASE + "/documents/doc-a", content=SOURCE, headers=identity).status_code == 403
        assert client.post("/chat", json=question, headers=identity).status_code == 403
        feedback = {"knowledge_base": "insurance", "submission_id": "submission-001", "answer_id": "prior-answer",
                    "category": "helpful", "comment": "Prior answer.", "command_id": "replay-1"}
        assert client.post("/feedback", json=feedback, headers=identity).status_code == 403
        review = {"candidate_sha256": doc_a["candidate_sha256"], "decision": "approve", "rationale": "Cache replay."}
        assert client.post(public, json=review, headers=identity).status_code == 403

    check_denied(limited)
    changed = policy()
    changed["submissions"][0]["documents"]["doc-b"] = []
    publish(path, changed)
    check_denied(full)  # same JWT and app; the replaced file takes effect.
    iq.assert_not_called()
    read.assert_not_called()
    assert citation(client, full, doc_b).status_code == 404
    assert citation(client, full, doc_a).status_code == 200
    other_tenant = policy()
    other_tenant["submissions"][0]["tenant_id"] = READER_B
    publish(path, other_tenant)
    assert citation(client, full, doc_a).status_code == 403
    path.unlink()
    assert citation(client, full, doc_a).status_code == 403


def test_mcp_checks_the_current_grant_on_every_tool_call(environment, monkeypatch):
    path, rt, _client, headers, _staged, verifier = environment
    monkeypatch.setenv("FUSION_MCP_RESOURCE_URL", "https://gateway.example.test/ontology-fusion/mcp")
    monkeypatch.setenv("FUSION_MCP_ACCESS", "read-write")
    server = build_server(rt, verifier=verifier)
    args = {"knowledge_base": "insurance", "submission_id": "submission-001", **TIMES}
    chat = {"request": application.request().model_dump(mode="json")}

    async def scenario():
        tokens = EntraMCPVerifier(verifier)
        limited = await tokens.verify_token(headers(READER_A)["Authorization"].split()[1])
        full = await tokens.verify_token(headers(READER_B)["Authorization"].split()[1])
        async with create_connected_server_and_client_session(server) as client:
            with patch("ontology_fusion.mcp_server.get_access_token", return_value=limited), patch.object(rt, "iq_clients") as iq:
                assert (await client.call_tool("query_facts", args)).isError
                assert (await client.call_tool("ask_knowledge", chat)).isError
                scope = {"knowledge_base": "insurance", "submission_id": "submission-001"}
                with (patch.object(rt.pipeline.archive, "read") as read,
                      patch.object(rt.pipeline.store, "as_of_predicates") as query):
                    search = await client.call_tool("search_approved_evidence", scope | {
                        "request": {**TIMES, "query": "coverage"}})
                    assessment = await client.call_tool("assess_published_gl_guideline", scope | {
                        "guideline_sha256": "0" * 64, "times": TIMES})
                    assert all(result.isError and "Access denied" in result.content[0].text for result in (search, assessment))
                    read.assert_not_called()
                    query.assert_not_called()
                iq.assert_not_called()
            with patch("ontology_fusion.mcp_server.get_access_token", return_value=full):
                result = await client.call_tool("query_facts", args)
                assert not result.isError
                data = result.structuredContent or json.loads(result.content[0].text)
                assert data["facts"]
                publish(path, {"version": 1, "submissions": []})
                assert (await client.call_tool("query_facts", args)).isError

    asyncio.run(scenario())


@pytest.mark.parametrize("corruption", ["malformed", "duplicate", "subject", "version", "tenant", "unsafe", "empty-docs", "oversized"])
def test_configured_policy_fails_closed_on_invalid_input(tmp_path, monkeypatch, corruption):
    path = tmp_path / "policy.json"
    monkeypatch.setenv("FUSION_DOCUMENT_ACCESS_FILE", str(path))
    value = policy()
    entry = value["submissions"][0]
    if corruption == "malformed":
        path.write_text("{")
    elif corruption == "duplicate":
        path.write_text('{"version":1,"submissions":[],"submissions":[]}')
    elif corruption == "oversized":
        path.write_bytes(b" " * (1024 * 1024 + 1))
    else:
        if corruption == "subject":
            entry["documents"]["doc-b"] = ["*"]
        elif corruption == "version":
            value["version"] = True
        elif corruption == "tenant":
            entry["tenant_id"] = "not-a-tenant"
        elif corruption == "unsafe":
            entry["documents"]["../other"] = [READER_B]
        elif corruption == "empty-docs":
            entry["documents"] = {}
        publish(path, value)
    with pytest.raises(PermissionError, match="policy unavailable"):
        load_document_access()


def test_preflight_reports_unreadable_document_policy_without_its_location(tmp_path, monkeypatch):
    path = tmp_path / "private-grants.json"
    monkeypatch.setenv("FUSION_DOCUMENT_ACCESS_FILE", str(path))
    monkeypatch.setenv("ENTRA_TENANT_ID", TENANT)
    issues = check_settings("insurance")
    assert "Mount a readable and valid FUSION_DOCUMENT_ACCESS_FILE." in issues
    assert all(str(path) not in issue for issue in issues)
