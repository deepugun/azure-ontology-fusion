"""Contract tests for the documented 2026 Foundry IQ extractive REST shape."""
import json

import httpx
import pytest

from ontology_fusion.integrations.foundry_iq import FoundryIQClient, PREVIEW_API
from ontology_fusion.integrations.http import IntegrationError, SafeHTTP


def client(response, *, preview=False, user_token=None):
    calls = []

    def handler(req):
        calls.append(req)
        return httpx.Response(response[0], json=response[1])

    transport = SafeHTTP("https://example.search.windows.net", lambda _: "service-token",
                         "https://search.azure.com/.default",
                         allowed_hosts=(".search.windows.net",),
                         client=httpx.Client(transport=httpx.MockTransport(handler)), attempts=1)
    instance = FoundryIQClient("https://example.search.windows.net", "policy-kb", lambda _: "service-token",
                               preview=preview, user_token_provider=(lambda _: user_token) if user_token is not None else None,
                               transport=transport)
    return instance, calls


def payload(ref_id="0"):
    return {"response": [{"role": "assistant", "content": [{"type": "text", "text": json.dumps([
        {"ref_id": ref_id, "title": "Submission", "content": "Occurrence limit: $2M"}])}]}],
        "references": [{"id": "0", "type": "searchIndex", "docKey": "policy1"}]}


def test_grounded_retrieve_and_ga_contract():
    adapter, calls = client((200, payload()))
    assert adapter.retrieve("What is the limit?")[0]["source_id"] == "policy1"
    assert "api-version=2026-10-01" in str(calls[0].url)
    body = json.loads(calls[0].content)
    assert body["outputMode"] == "extractiveData"
    assert body["retrievalReasoningEffort"] == {"kind": "minimal"}
    assert "authorization" in calls[0].headers


def test_preview_and_delegated_query_source_token():
    adapter, calls = client((200, payload()), preview=True, user_token="user-token")
    adapter.retrieve("coverage")
    assert PREVIEW_API in str(calls[0].url)
    assert calls[0].headers["x-ms-query-source-authorization"] == "user-token"


def test_unknown_citation_fails_closed():
    adapter, _ = client((200, payload("unrecognized")))
    with pytest.raises(IntegrationError, match="no retained reference"):
        adapter.retrieve("coverage")


def test_partial_result_fails_closed():
    adapter, _ = client((206, payload()))
    with pytest.raises(IntegrationError):
        adapter.retrieve("coverage")


def test_invalid_configuration_and_query():
    with pytest.raises(ValueError):
        FoundryIQClient("https://example.search.windows.net", "../unsafe", lambda _: "token")
    adapter, _ = client((200, payload()))
    with pytest.raises(ValueError):
        adapter.retrieve(" ")


def test_no_user_token_fails_before_network():
    adapter, calls = client((200, payload()), user_token="")
    with pytest.raises(PermissionError):
        adapter.retrieve("coverage")
    assert not calls
