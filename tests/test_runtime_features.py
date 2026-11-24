"""Exercise runtime wiring for optional IQ sources and extraction recovery."""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import httpx
import pytest
from fastapi.testclient import TestClient

from ontology_fusion.api import create_app
from ontology_fusion.auth import demo_principal
from ontology_fusion.contracts import ChatRequest
from ontology_fusion.integrations.foundry_iq import GA_API, PREVIEW_API, SEARCH_SCOPE
from ontology_fusion.runtime import create_runtime

PROJECT = Path(__file__).resolve().parents[1]
QUESTION = ChatRequest(knowledge_base="insurance", submission_id="submission-001",
                       question="What is covered?", valid_at="2026-01-01T00:00:00Z",
                       known_at="2026-11-20T00:00:00Z", include_foundry_iq=True)


@pytest.fixture
def configured_runtime(tmp_path, monkeypatch):
    monkeypatch.setenv("FOUNDRY_IQ_ENDPOINT", "https://fixture.search.windows.net")
    monkeypatch.setenv("FOUNDRY_IQ_KNOWLEDGE_BASES_JSON", '{"insurance":"policy-kb"}')
    monkeypatch.setenv("ENTRA_OBO_CLIENT_SECRET", "fixture-secret")
    monkeypatch.setenv("ENTRA_TENANT_ID", "fixture-tenant")
    monkeypatch.setenv("ENTRA_API_CLIENT_ID", "fixture-client")
    runtime = create_runtime(PROJECT, tmp_path)
    runtime.local = False
    yield runtime
    runtime.pipeline.store.close()


@pytest.mark.parametrize(("version", "status_code"), [(GA_API, 200), (PREVIEW_API, 200), (GA_API, 403)])
def test_chat_combines_four_iq_sources_and_isolates_foundry_denial(configured_runtime, monkeypatch, version, status_code):
    fabric_endpoint = "https://api.fabric.microsoft.com/v1/mcp/dataPlane/workspaces/w/items/o/ontologyEndpoint"
    monkeypatch.setenv("FABRIC_ONTOLOGY_MCP_ENDPOINT", fabric_endpoint)
    monkeypatch.setenv("FABRIC_ONTOLOGY_READ_TOOL", "query_ontology")
    monkeypatch.setenv("FABRIC_ONTOLOGY_QUERY_ARGUMENT", "query")
    monkeypatch.setenv("FABRIC_ONTOLOGY_FIXED_ARGUMENTS", "{}")
    monkeypatch.setenv("WEB_IQ_APP_ID", "fixture-web-app")
    public_query = "General liability coverage definition"
    question = QUESTION.model_copy(update={"include_work_iq": True, "include_fabric_iq": True,
                                           "public_web_query": public_query,
                                           "question": "What is covered by our internal policy GL-2026-001?"})

    async def mcp_result(remote, tool, arguments):
        assert arguments["query"] == question.question
        if tool == "retrieve":
            return {"structuredContent": {"application/vnd.ms-workiq.retrieval": {
                "results": [{"id": "work-note", "markdown": "Work hit"}]}}}
        assert tool == "query_ontology"
        return {"content": [{"type": "text", "text": "Fabric hit"}]}

    monkeypatch.setattr("ontology_fusion.integrations.iq.RemoteMCPClient.call_tool", mcp_result)
    if version == GA_API:
        monkeypatch.delenv("FOUNDRY_IQ_API_VERSION", raising=False)
    else:
        monkeypatch.setenv("FOUNDRY_IQ_API_VERSION", version)
    service_credential = Mock()
    service_credential.get_token.return_value.token = "service-search-token"
    monkeypatch.setattr("ontology_fusion.runtime.azure_credential", lambda: service_credential)
    user_credential = Mock()
    user_credential.get_token.return_value.token = "user-search-token"
    exchange = Mock(return_value=user_credential)
    monkeypatch.setattr("azure.identity.OnBehalfOfCredential", exchange)
    sent = []

    def handle_request(transport, request):
        sent.append(request)
        if request.url.host == "api.microsoft.ai":
            return httpx.Response(200, json={"webResults": [{"url": "https://example.org/coverage", "content": "Web hit"}]})
        assert request.url.host == "fixture.search.windows.net"
        if status_code == 403:
            return httpx.Response(403, json={"error": {"message": "private upstream denial"}})
        return httpx.Response(status_code, json={
            "references": [{"id": "1", "docKey": "reviewed-row", "citationUrl": "urn:source:reviewed-row"}],
            "response": [{"content": [{"type": "text", "text": '[{"ref_id":"1","content":"Cited text"}]'}]}],
        })
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle_request)
    app = create_app(configured_runtime, verifier=SimpleNamespace(verify=lambda token: demo_principal()))
    with TestClient(app) as client:
        response = client.post("/chat", headers={"Authorization": "Bearer incoming-api-token"},
                               json=question.model_dump())
    assert response.status_code == 200
    answer = response.json()
    assert {s["source"]: s["status"] for s in answer["sources"] if s["source"].endswith("_iq")} == {
        "work_iq": "available", "fabric_iq": "available", "web_iq": "available",
        "foundry_iq": "forbidden" if status_code == 403 else "available"}
    expected = {"work_iq": ("Work hit", "work-note"), "fabric_iq": ("Fabric hit", fabric_endpoint),
                "web_iq": ("Web hit", "https://example.org/coverage")}
    if status_code == 200:
        expected["foundry_iq"] = ("Cited text", "urn:source:reviewed-row")
    assert {c["source"]: (c["text"], c["locator"]) for c in answer["citations"]} == expected
    assert all(c["external_live"] for c in answer["citations"])
    assert "private upstream denial" not in response.text
    search_request, = [r for r in sent if r.url.host == "fixture.search.windows.net"]
    assert search_request.url.path == "/knowledgebases/policy-kb/retrieve"
    assert search_request.url.params["api-version"] == version
    assert json.loads(search_request.content)["intents"][0]["search"] == question.question
    assert search_request.headers["Authorization"] == "Bearer service-search-token"
    assert search_request.headers["x-ms-query-source-authorization"] == "user-search-token"
    web_request, = [r for r in sent if r.url.host == "api.microsoft.ai"]
    assert json.loads(web_request.content)["query"] == public_query
    assert question.question.encode() not in web_request.content
    assert "x-ms-query-source-authorization" not in web_request.headers
    assert exchange.call_args.kwargs["user_assertion"] == "incoming-api-token"
    service_credential.get_token.assert_has_calls([call(SEARCH_SCOPE), call("https://api.microsoft.ai/.default")], any_order=True)
    user_credential.get_token.assert_called_once_with(SEARCH_SCOPE)


def test_foundry_requires_selection_binding_and_delegation(configured_runtime, monkeypatch):
    token = "incoming-api-token"
    assert configured_runtime.iq_clients(token, QUESTION.model_copy(update={"include_foundry_iq": False})) == {}
    assert configured_runtime.iq_clients(token, QUESTION.model_copy(update={"knowledge_base": "unmapped"})) == {}
    assert configured_runtime.iq_clients("", QUESTION) == {}
    monkeypatch.delenv("ENTRA_OBO_CLIENT_SECRET")
    assert configured_runtime.iq_clients(token, QUESTION) == {}


def test_recovery_budget_applies_to_rehearsal_and_incomplete_documents(tmp_path, monkeypatch):
    monkeypatch.setenv("FUSION_RECOVERY_PASSES", "2")
    runtime = create_runtime(PROJECT, tmp_path)
    try:
        assert runtime.pipeline.recovery_passes == 2
        source = (PROJECT / "examples/submission/submission.md").read_text().replace("Currency: USD", "")
        staged = runtime.pipeline.stage(demo_principal(), "insurance", "submission-001", "submission-001",
                                        source.encode(), "text/markdown")
        assert staged["errors"]
    finally:
        runtime.pipeline.store.close()


@pytest.mark.parametrize("invalid", ["-1", "4", "one"])
def test_recovery_budget_rejects_invalid_configuration(tmp_path, monkeypatch, invalid):
    monkeypatch.setenv("FUSION_RECOVERY_PASSES", invalid)
    with pytest.raises(ValueError, match="FUSION_RECOVERY_PASSES"):
        create_runtime(PROJECT, tmp_path)
