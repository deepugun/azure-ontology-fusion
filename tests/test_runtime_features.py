"""Exercise runtime wiring for reviewed Search KB bindings and extraction recovery."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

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
def test_foundry_chat_uses_reviewed_kb_and_scoped_credentials(configured_runtime, monkeypatch, version, status_code):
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
        return httpx.Response(status_code, json={
            "references": [{"id": "1", "docKey": "reviewed-row", "citationUrl": "urn:source:reviewed-row"}],
            "response": [{"content": [{"type": "text", "text": '[{"ref_id":"1","content":"Cited text"}]'}]}],
        })
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle_request)
    app = create_app(configured_runtime, verifier=SimpleNamespace(verify=lambda token: demo_principal()))
    with TestClient(app) as client:
        response = client.post("/chat", headers={"Authorization": "Bearer incoming-api-token"},
                               json=QUESTION.model_dump())
    assert response.status_code == 200
    foundry_status, = [s["status"] for s in response.json()["sources"] if s["source"] == "foundry_iq"]
    if status_code == 403:
        assert foundry_status == "forbidden"
        assert response.json()["citations"] == []
    else:
        assert foundry_status == "available"
        citation, = response.json()["citations"]
        assert citation["text"] == "Cited text" and citation["external_live"]
        assert citation["locator"] == "urn:source:reviewed-row"
    call, = sent
    assert call.url.path == "/knowledgebases/policy-kb/retrieve"
    assert call.url.params["api-version"] == version
    assert call.headers["Authorization"] == "Bearer service-search-token"
    assert call.headers["x-ms-query-source-authorization"] == "user-search-token"
    assert exchange.call_args.kwargs["user_assertion"] == "incoming-api-token"
    service_credential.get_token.assert_called_once_with(SEARCH_SCOPE)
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
