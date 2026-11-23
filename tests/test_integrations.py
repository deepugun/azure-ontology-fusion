"""Offline protocol/SDK contract checks using the project's single submission.

These checks exercise request construction and failure boundaries. They do not
assert that a remote Azure/Fabric/Microsoft 365 service was contacted.
"""

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from ontology_fusion.contracts import digest
from ontology_fusion.extraction import grounded_extract
from ontology_fusion.fixtures import FixtureModel
from ontology_fusion.integrations.content_understanding import ContentUnderstandingClient, markdown_from_result
from ontology_fusion.integrations.foundry import FoundryClient
from ontology_fusion.integrations.fabric_sql import COLUMNS, FabricSQLReader, SQL_COPT_SS_ACCESS_TOKEN, sql_connection_factory
from ontology_fusion.integrations.http import IntegrationError, SafeHTTP
from ontology_fusion.integrations.iq import (
    FABRIC_IQ_ENDPOINT, FABRIC_IQ_SCOPE, FABRIC_IQ_VARIANT, FABRIC_TOOLS, WORK_IQ_ENDPOINT, WORK_IQ_SCOPE,
    FabricIQClient, FabricOntologyClient, RemoteMCPClient, WorkIQClient,
)
from ontology_fusion.integrations.storage import AzureBlobStore, OneLakeFiles
from ontology_fusion.integrations.web_iq import WebIQClient
from ontology_fusion.ontology import OntologyBundle

ROOT = Path(__file__).resolve().parents[1]


def submission_text():
    path = ROOT / "examples/submission/submission.md"
    if not path.exists():
        path = ROOT / "examples/submission.txt"
    return path.read_text()


def token(scope):
    assert scope.startswith(("https://", "api://"))
    return "offline-test-token"


def client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_cu_creates_versioned_analyzer_then_analyzes_all_markdown():
    seen = []

    def handler(request):
        seen.append(request)
        path = request.url.path
        if request.method == "PUT":
            body = json.loads(request.content)
            assert body["baseAnalyzerId"] == "prebuilt-document"
            assert body["config"]["returnDetails"] is True
            assert request.url.params["allowReplace"] == "false"
            return httpx.Response(201, json={"status": "creating"}, headers={"Operation-Location": "https://demo.services.ai.azure.com/contentunderstanding/analyzers/fusion-v1/operations/op1?api-version=2025-11-01"})
        if "/operations/" in path:
            return httpx.Response(200, json={"status": "Succeeded"})
        if request.method == "POST":
            assert path.endswith(":analyzeBinary")
            assert request.url.params["stringEncoding"] == "codePoint"
            assert request.content == submission_text().encode()
            return httpx.Response(202, headers={"Operation-Location": "https://demo.services.ai.azure.com/contentunderstanding/analyzerResults/op2?api-version=2025-11-01"})
        if "/analyzerResults/" in path:
            return httpx.Response(200, json={"status": "Succeeded", "result": {"contents": [{"markdown": submission_text(), "pages": [{"pageNumber": 1}]}]}})
        return httpx.Response(200, json={"analyzerId": "fusion-v1", "status": "ready"})

    cu = ContentUnderstandingClient("https://demo.services.ai.azure.com", token, client=client(handler), sleep=lambda _: None)
    assert cu.create_analyzer("fusion-v1")["status"] == "ready"
    parsed = cu.analyze_bytes("fusion-v1", submission_text().encode(), "text/plain")
    assert parsed.markdown == submission_text()
    assert parsed.raw_response["result"]["contents"][0]["pages"][0]["pageNumber"] == 1
    assert len(seen) == 5
    assert all(req.headers["authorization"] == "Bearer offline-test-token" for req in seen)


def test_cu_native_markdown_preserves_bytes_and_extraction_offsets_without_calling_azure():
    def unexpected(_):
        pytest.fail("native Markdown must not request credentials or call Azure")

    cu = ContentUnderstandingClient("https://demo.services.ai.azure.com", unexpected, client=client(unexpected))
    text = "\ufeff# 🧾 Cafe\u0301\r\n" + submission_text().replace("\n", "\r\n")
    raw = text.encode("utf-8")
    parsed = cu.analyze_bytes("fusion-v1", raw, "text/markdown")
    assert parsed.markdown == text and parsed.markdown.encode("utf-8") == raw
    assert parsed.raw_response == {"mode": "native_text", "content_type": "text/markdown", "encoding": "utf-8"}
    model = FixtureModel(json.loads((ROOT / "examples/submission/expected-fields.json").read_text()))
    extraction = grounded_extract(model, parsed.markdown, raw, "submission-001", OntologyBundle.load(ROOT / "ontology/baseline"))
    assert not extraction.errors
    assert extraction.source_sha256 == extraction.markdown_sha256 == digest(raw)
    field = extraction.fields["policyNumber"]
    assert field.start == text.index(field.quote)
    assert text[field.start:field.end] == field.quote


@pytest.mark.parametrize(("source", "media_type"), [
    ((ROOT / "examples/submission/submission.pdf").read_bytes(), "application/pdf"),
    (b"\xff\xd8\xff\xe0\x00\x10JFIF\x00", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR", "image/png"),
    (b"II\x2a\x00\x08\x00\x00\x00", "image/tiff"),
    (b"MM\x00\x2a\x00\x00\x00\x08", "image/tiff"),
], ids=["pdf", "jpeg", "png", "little-endian-tiff", "big-endian-tiff"])
def test_cu_octet_stream_dispatches_original_bytes_with_recognized_media_type(source, media_type):
    methods = []
    def handler(request):
        methods.append(request.method)
        if request.method == "POST":
            assert request.url.path.endswith(":analyzeBinary")
            assert request.headers["Content-Type"] == media_type
            assert request.content == source
            return httpx.Response(202, headers={"Operation-Location": "https://demo.services.ai.azure.com/contentunderstanding/analyzerResults/sample"})
        return httpx.Response(200, json={"status": "Succeeded", "result": {"contents": [{"markdown": "remote result"}]}})

    cu = ContentUnderstandingClient("https://demo.services.ai.azure.com", token, client=client(handler))
    parsed = cu.analyze_bytes("fusion-v1", source, "application/octet-stream")
    assert parsed.markdown == "remote result"
    assert parsed.raw_response["status"] == "Succeeded"
    assert methods == ["POST", "GET"]


@pytest.mark.parametrize(("media_type", "source", "error"), [
    ("text/markdown", b"", "between 1 byte and 50 MiB"),
    ("text/markdown", b" \r\n", "empty Markdown"),
    ("text/markdown", b"\xff\xfe", "UTF-8"),
    ("application/octet-stream", b"plain text", "Unrecognized binary"),
    ("application/octet-stream", b"missing-header %PDF-1.4", "Unrecognized binary"),
    ("application/octet-stream", b"\x89PNG\r\n\x1a", "Unrecognized binary"),
])
def test_cu_rejects_invalid_native_or_unidentified_binary_without_network(media_type, source, error):
    def unexpected(_):
        pytest.fail("invalid input must not request credentials or call Azure")

    cu = ContentUnderstandingClient("https://demo.services.ai.azure.com", unexpected, client=client(unexpected))
    with pytest.raises(ValueError, match=error):
        cu.analyze_bytes("fusion-v1", source, media_type)


@pytest.mark.parametrize("location", ["https://evil.invalid/contentunderstanding/analyzerResults/x", "https://demo.services.ai.azure.com@evil.invalid/contentunderstanding/analyzerResults/x"])
def test_cu_rejects_cross_origin_poll_before_forwarding_token(location):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(202, headers={"Operation-Location": location})

    cu = ContentUnderstandingClient("https://demo.services.ai.azure.com", token, client=client(handler), sleep=lambda _: None)
    with pytest.raises(IntegrationError, match="cross-origin"):
        cu.analyze("fusion-v1", submission_text().encode(), "text/plain")
    assert len(calls) == 1


def test_cu_polling_exhaustion_and_missing_markdown_fail_closed():
    def handler(request):
        if request.method == "POST":
            return httpx.Response(202, headers={"Operation-Location": "https://demo.services.ai.azure.com/contentunderstanding/analyzerResults/x"})
        return httpx.Response(200, json={"status": "Running"}, headers={"Retry-After": "0"})

    cu = ContentUnderstandingClient("https://demo.services.ai.azure.com", token, client=client(handler), max_polls=2, sleep=lambda _: None)
    with pytest.raises(IntegrationError, match="polling budget"):
        cu.analyze("fusion-v1", b"sample", "text/plain")
    with pytest.raises(IntegrationError, match="partial extraction"):
        markdown_from_result({"contents": [{"markdown": submission_text()}, {}]})


def test_http_retries_get_but_never_replays_ambiguous_generation_post():
    calls, sleeps = [], []

    def handler(request):
        calls.append(request.method)
        return httpx.Response(503 if len(calls) < 3 else 200, json={"ok": True}, headers={"Retry-After": "0"})

    http = SafeHTTP("https://demo.openai.azure.com", token, "https://ai.azure.com/.default", allowed_hosts=(".openai.azure.com",), client=client(handler), sleep=sleeps.append)
    assert http.request("GET", "/status").status_code == 200
    assert len(calls) == 3
    calls.clear()
    with pytest.raises(IntegrationError, match="HTTP 503"):
        http.request("POST", "/openai/v1/chat/completions", json={})
    assert len(calls) == 1


def test_http_rejects_redirect_and_oversized_response():
    http = SafeHTTP("https://demo.openai.azure.com", token, "https://ai.azure.com/.default", allowed_hosts=(".openai.azure.com",), client=client(lambda r: httpx.Response(302, headers={"Location": "https://evil.invalid"})))
    with pytest.raises(IntegrationError, match="HTTP 302"):
        http.request("GET", "/x")
    http = SafeHTTP("https://demo.openai.azure.com", token, "https://ai.azure.com/.default", allowed_hosts=(".openai.azure.com",), max_response_bytes=5, client=client(lambda r: httpx.Response(200, content=b"123456")))
    with pytest.raises(IntegrationError, match="size limit"):
        http.request("GET", "/x")


VALUE_SCHEMA = {"type": "object", "properties": {"source": {"type": "string"}}, "required": ["source"], "additionalProperties": False}


def test_foundry_uses_v1_strict_schema_and_full_source_markdown():
    def handler(request):
        assert request.url.path == "/openai/v1/chat/completions"
        body = json.loads(request.content)
        assert body["model"] == "extraction-deployment"
        assert body["response_format"]["json_schema"]["strict"] is True
        assert submission_text() in body["messages"][1]["content"]
        assert "approved insurance ontology" in body["messages"][0]["content"]
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"source": submission_text()})}}]})

    llm = FoundryClient("https://demo.openai.azure.com", "extraction-deployment", token, client=client(handler))
    result = llm.extract(submission_text(), VALUE_SCHEMA, "approved insurance ontology")
    assert result["source"] == submission_text()


@pytest.mark.parametrize("choice", [
    {"finish_reason": "length", "message": {"content": '{}'}},
    {"finish_reason": "stop", "message": {"refusal": "safety"}},
    {"finish_reason": "stop", "message": {"content": '{"source":12}'}},
    {"finish_reason": "stop", "message": {"content": 'not json'}},
])
def test_foundry_rejects_refused_truncated_and_invalid_outputs(choice):
    llm = FoundryClient("https://demo.openai.azure.com", "extraction", token, client=client(lambda r: httpx.Response(200, json={"choices": [choice]})))
    with pytest.raises(IntegrationError):
        llm.complete_json(messages=[{"role": "user", "content": submission_text()}], schema=VALUE_SCHEMA)


def test_foundry_does_not_silently_truncate_large_prompts():
    llm = FoundryClient("https://demo.openai.azure.com", "extraction", token, client=client(lambda r: pytest.fail("oversized prompt reached cloud")))
    with pytest.raises(ValueError, match="chunk"):
        llm.complete_json([{"role": "user", "content": submission_text() * 1000}], VALUE_SCHEMA)


def test_web_iq_uses_real_rest_contract_and_keeps_external_citations():
    def handler(request):
        assert request.url.host == "api.microsoft.ai"
        assert request.url.path == "/v3/search/web"
        assert request.url.params["APPID"] == "configured-appid"
        body = json.loads(request.content)
        assert body == {"query": "What does each occurrence mean?", "maxResults": 5, "contentFormat": "passage", "maxLength": 3000}
        return httpx.Response(200, json={"webResults": [{"title": "Glossary", "url": "https://example.org/glossary", "content": "Definition", "crawledAt": "2026-11-20T00:00:00Z"}], "traceId": "offline-fixture"})

    web = WebIQClient(token, client=client(handler), app_id="configured-appid")
    hits = web.search("What does each occurrence mean?")
    assert hits[0]["source"] == "web_iq"
    assert hits[0]["trust"] == "external"
    assert hits[0]["locator"] == "https://example.org/glossary"


class FakeSession:
    def __init__(self, tools, result):
        self.tools, self.result, self.calls, self.initialized = tools, result, [], False

    async def initialize(self):
        self.initialized = True

    async def list_tools(self, cursor=None):
        assert self.initialized
        return {"tools": self.tools}

    async def call_tool(self, name, arguments, **kwargs):
        self.calls.append((name, arguments))
        return self.result

    @asynccontextmanager
    async def factory(self):
        yield self


QUERY_SCHEMA = {"type": "object", "properties": {"query": {"type": "string"}, "strategy": {"enum": ["grounding"]}}, "required": ["query", "strategy"], "additionalProperties": False}


def test_work_iq_discovers_and_uses_current_vendor_structured_payload():
    session = FakeSession([{"name": "retrieve", "inputSchema": QUERY_SCHEMA}], {
        "content": [], "structuredContent": {"application/vnd.ms-workiq.retrieval": {
            "stoppedReason": "completed", "results": [{"id": "same-submission-review", "markdown": submission_text(), "url": "https://tenant.sharepoint.com/review"}],
        }},
    })
    remote = RemoteMCPClient(WORK_IQ_ENDPOINT, token, WORK_IQ_SCOPE, allowed_tools=frozenset({"retrieve"}), session_factory=session.factory)
    hits = asyncio.run(WorkIQClient(remote).retrieve("Find the review of this submission"))
    assert hits[0]["text"] == submission_text()
    assert hits[0]["source"] == "work_iq"
    assert len(session.calls) == 1
    with pytest.raises(IntegrationError, match="allowlist"):
        asyncio.run(remote.call_tool("sendMail", {}))


def test_mcp_live_schema_drift_fails_before_tool_call():
    schema = {"type": "object", "required": ["newRequiredParameter"], "properties": {"newRequiredParameter": {"type": "string"}}}
    session = FakeSession([{"name": "retrieve", "inputSchema": schema}], {})
    remote = RemoteMCPClient(WORK_IQ_ENDPOINT, token, WORK_IQ_SCOPE, allowed_tools=frozenset({"retrieve"}), session_factory=session.factory)
    with pytest.raises(IntegrationError, match="current MCP tool contract"):
        asyncio.run(remote.call_tool("retrieve", {"query": "hello"}))
    assert session.calls == []


def test_fabric_iq_exposes_discovered_read_tools_without_fake_ask():
    schema = {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"], "additionalProperties": False}
    session = FakeSession([{"name": "DiscoverArtifacts", "inputSchema": schema}], {"structuredContent": {"items": []}})
    remote = RemoteMCPClient(FABRIC_IQ_ENDPOINT, token, FABRIC_IQ_SCOPE, allowed_tools=FABRIC_TOOLS, session_factory=session.factory)
    fabric = FabricIQClient(remote)
    assert remote.transport_headers == {"X-Variants": FABRIC_IQ_VARIANT}
    assert asyncio.run(fabric.list_tools())[0]["name"] == "DiscoverArtifacts"
    assert asyncio.run(fabric.call_tool("DiscoverArtifacts", {"name": "Insurance"}))["structuredContent"] == {"items": []}
    with pytest.raises(IntegrationError):
        asyncio.run(fabric.call_tool("ask", {"question": "policy limit"}))


def test_fabric_ontology_preview_uses_explicit_discovered_query_contract():
    endpoint = "https://api.fabric.microsoft.com/v1/mcp/dataPlane/workspaces/00000000-0000-0000-0000-000000000001/items/00000000-0000-0000-0000-000000000002/ontologyEndpoint"
    schema = {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"], "additionalProperties": False}
    session = FakeSession([{"name": "configured_read_query", "inputSchema": schema}], {"structuredContent": {"rows": [{"source": "same submission"}]}})
    remote = RemoteMCPClient(endpoint, token, "https://api.fabric.microsoft.com/.default", allowed_tools=frozenset({"configured_read_query"}), session_factory=session.factory)
    ontology = FabricOntologyClient(remote, read_only_tool="configured_read_query", query_argument="question")
    hits = asyncio.run(ontology.retrieve("Which coverage belongs to the policy?"))
    assert hits[0]["source"] == "fabric_iq"
    assert hits[0]["metadata"]["bitemporal"] is False


class FakeFile:
    url = "https://example.blob.core.windows.net/records/tenant/submission/raw"

    def __init__(self):
        self.data = None

    def upload_blob(self, data, **kwargs):
        from azure.core.exceptions import ResourceExistsError
        assert kwargs["overwrite"] is False
        if self.data is not None:
            raise ResourceExistsError("exists")
        self.data = data

    upload_data = upload_blob

    def get_blob_properties(self):
        return SimpleNamespace(size=len(self.data))

    get_file_properties = get_blob_properties

    def download_blob(self):
        return SimpleNamespace(readall=lambda: self.data)

    download_file = download_blob


def test_blob_and_onelake_idempotent_immutable_writes_and_readback():
    data = submission_text().encode()
    blob = FakeFile()
    archive = AzureBlobStore(SimpleNamespace(get_blob_client=lambda **kw: blob), "records")
    first = archive.put_immutable("tenant/submission/raw", data, "text/markdown")
    assert archive.put_immutable("tenant/submission/raw", data, "text/markdown") == first
    assert archive.read("tenant/submission/raw") == data
    with pytest.raises(IntegrationError, match="different bytes"):
        archive.put_immutable("tenant/submission/raw", data + b"correction")
    with pytest.raises(ValueError, match="traversal"):
        archive.read("../different-tenant/raw")
    file = FakeFile()
    filesystem = SimpleNamespace(get_file_client=lambda p: file, get_directory_client=lambda p: SimpleNamespace(create_directory=lambda: None))
    lake = OneLakeFiles(filesystem, "Insurance.Lakehouse")
    assert lake.put_immutable("tenant/submission/raw", data)["size_bytes"] == len(data)
    assert lake.read("tenant/submission/raw") == data
    assert lake.put_immutable("tenant/submission/raw", data)["sha256"] == first["sha256"]


def test_sql_connection_uses_tls_and_correct_entra_token_struct():
    import struct
    calls = []
    connection = SimpleNamespace(timeout=None)
    def connect(dsn, **kwargs):
        calls.append((dsn, kwargs))
        return connection
    factory = sql_connection_factory("demo.datawarehouse.fabric.microsoft.com", "Insurance", token, connector=connect)
    assert factory() is connection
    dsn, kwargs = calls[0]
    assert "Encrypt=yes;TrustServerCertificate=no" in dsn
    assert "UID=" not in dsn and "Authentication=" not in dsn
    packed = kwargs["attrs_before"][SQL_COPT_SS_ACCESS_TOKEN]
    assert struct.unpack("<I", packed[:4])[0] == len(packed[4:])
    assert packed[4:].decode("utf-16-le") == "offline-test-token"
    with pytest.raises(ValueError):
        sql_connection_factory("evil.invalid", "Insurance", token)
    with pytest.raises(ValueError):
        sql_connection_factory("demo.database.windows.net", "Insurance;UID=attacker", token)


def test_fabric_sql_parameterized_scope_and_exact_decimal_values():
    from datetime import date
    from decimal import Decimal
    fixture = json.loads((ROOT / "examples/submission/fabric-snapshot.json").read_text())
    row = fixture["rows"][0]
    row = {**row, "tenant_id": fixture["tenant_id"], "effective_date": date.fromisoformat(row["effective_date"]), "each_occurrence_limit": Decimal(row["each_occurrence_limit"])}
    values = tuple(row[c] for c in COLUMNS)
    calls, closed = [], []
    cursor = SimpleNamespace(
        description=[(c,) for c in COLUMNS],
        execute=lambda sql, *params: calls.append((sql, params)),
        fetchmany=lambda n: [values], close=lambda: closed.append("cursor"),
    )
    connection = SimpleNamespace(cursor=lambda: cursor, close=lambda: closed.append("connection"))
    reader = FabricSQLReader(lambda: connection)
    result = reader.read_snapshot(fixture["tenant_id"], row["policy_number"], knowledge_base=fixture["knowledge_base"], submission_id=fixture["submission_id"], captured_at=fixture["captured_at"])
    assert result["rows"][0]["each_occurrence_limit"] == "2000000"
    assert result["rows"][0]["effective_date"] == "2026-01-01"
    assert "?" in calls[0][0] and row["policy_number"] not in calls[0][0]
    assert calls[0][1] == (fixture["tenant_id"], row["policy_number"])
    assert closed == ["cursor", "connection"]


@pytest.mark.parametrize("violation", ["too_many", "wrong_tenant", "wrong_schema"])
def test_fabric_sql_rejects_unsafe_source_results_and_closes(violation):
    fixture = json.loads((ROOT / "examples/submission/fabric-snapshot.json").read_text())
    row = {**fixture["rows"][0], "tenant_id": fixture["tenant_id"]}
    if violation == "wrong_tenant":
        row["tenant_id"] = "not-the-caller"
    rows = [tuple(row[c] for c in COLUMNS)] * (101 if violation == "too_many" else 1)
    closed = []
    cursor = SimpleNamespace(description=[("wrong",)] if violation == "wrong_schema" else [(c,) for c in COLUMNS], execute=lambda *a: None, fetchmany=lambda n: rows, close=lambda: closed.append("cursor"))
    connection = SimpleNamespace(cursor=lambda: cursor, close=lambda: closed.append("connection"))
    with pytest.raises(IntegrationError):
        FabricSQLReader(lambda: connection).read_snapshot(fixture["tenant_id"], row["policy_number"], knowledge_base="insurance", submission_id="submission-001")
    assert closed == ["cursor", "connection"]
