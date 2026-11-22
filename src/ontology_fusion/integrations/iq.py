"""Versioned MCP SDK 1.29 adapters with explicit delegated-user boundaries.

MCP owns initialize, framing, sessions, and Streamable HTTP. This module does not
reimplement JSON-RPC. Tool argument schemas are discovered for each session.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

import httpx
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

from .http import IntegrationError, TokenProvider, validate_endpoint

WORK_IQ_ENDPOINT = "https://workiq.svc.cloud.microsoft/mcp"
WORK_IQ_SCOPE = "api://workiq.svc.cloud.microsoft/WorkIQAgent.Ask"
FABRIC_IQ_ENDPOINT = "https://fabriciq.svc.cloud.microsoft/v1/mcp/fabriciq"
FABRIC_IQ_VARIANT = "Fabric.Routing.FabricIQ.V2"
# The app registration must hold delegated Item.Read.All and Item.Execute.All.
FABRIC_IQ_SCOPE = "https://analysis.windows.net/powerbi/api/.default"
FABRIC_ONTOLOGY_SCOPE = "https://api.fabric.microsoft.com/.default"
FABRIC_TOOLS = frozenset({"DiscoverArtifacts", "ResolveFabricItem", "GetReportMetadata", "GetSemanticModelSchema", "ValueSearch", "ExecuteQuery"})


def _dump(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else value.model_dump(mode="json", by_alias=True)


class RemoteMCPClient:
    def __init__(
        self, endpoint: str, delegated_token_provider: TokenProvider, scope: str,
        *, allowed_tools: frozenset[str], session_factory: Callable[..., Any] | None = None,
    ) -> None:
        self.endpoint = validate_endpoint(
            endpoint,
            ("workiq.svc.cloud.microsoft", "fabriciq.svc.cloud.microsoft", "api.fabric.microsoft.com"),
            allow_path=True,
        )
        self.token_provider, self.scope = delegated_token_provider, scope
        self.allowed_tools = allowed_tools
        self.session_factory = session_factory
        # /v1/ is an endpoint path, not the evolving tool-contract version.
        self.transport_headers = ({"X-Variants": FABRIC_IQ_VARIANT}
            if urlsplit(self.endpoint).path == "/v1/mcp/fabriciq" else {})

    @asynccontextmanager
    async def _session(self) -> AsyncIterator[Any]:
        if self.session_factory:
            async with self.session_factory() as session:
                await session.initialize()
                yield session
            return
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client

        # The caller supplies a per-request OBO/delegated token provider. A process
        # global service principal would violate both IQ services' contracts.
        token = self.token_provider(self.scope)
        if not token:
            raise IntegrationError("Delegated user authentication is required for Microsoft IQ")
        async with httpx.AsyncClient(
            headers={"Authorization": f"Bearer {token}", **self.transport_headers},
            timeout=httpx.Timeout(60, connect=10), follow_redirects=False,
        ) as http:
            async with streamable_http_client(self.endpoint, http_client=http) as (read, write, _):
                async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=60)) as session:
                    await session.initialize()
                    yield session

    async def _tools(self, session: Any) -> dict[str, dict[str, Any]]:
        tools: dict[str, dict[str, Any]] = {}
        cursor, seen = None, set()
        for _ in range(10):
            page = _dump(await session.list_tools(cursor=cursor))
            for tool in page.get("tools", []):
                if tool.get("name") in self.allowed_tools:
                    tools[tool["name"]] = tool
            cursor = page.get("nextCursor")
            if not cursor:
                return tools
            if cursor in seen:
                raise IntegrationError("MCP tool discovery repeated a pagination cursor")
            seen.add(cursor)
        raise IntegrationError("MCP tool discovery exceeded pagination budget")

    async def list_tools(self) -> list[dict[str, Any]]:
        async with asyncio.timeout(90):
            async with self._session() as session:
                return list((await self._tools(session)).values())

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name not in self.allowed_tools:
            raise IntegrationError("Tool is outside this application's read-only allowlist")
        async with asyncio.timeout(90):
            async with self._session() as session:
                tools = await self._tools(session)
                if name not in tools:
                    raise IntegrationError("Required MCP capability is unavailable in this tenant")
                schema = tools[name].get("inputSchema")
                if not isinstance(schema, dict):
                    raise IntegrationError("MCP tool omitted its input schema")
                try:
                    Draft202012Validator(schema).validate(arguments)
                except ValidationError:
                    raise IntegrationError("Arguments do not match the server's current MCP tool contract") from None
                result = _dump(await session.call_tool(name, arguments, read_timeout_seconds=timedelta(seconds=60)))
                if result.get("isError"):
                    raise IntegrationError("Remote MCP tool returned an error")
                if len(json.dumps(result)) > 2 * 1024 * 1024:
                    raise IntegrationError("Remote MCP result exceeds application grounding limit")
                return result


class WorkIQClient:
    def __init__(self, remote: RemoteMCPClient) -> None:
        if urlsplit(remote.endpoint).hostname != "workiq.svc.cloud.microsoft":
            raise ValueError("Work IQ requires the Work IQ endpoint")
        self.remote = remote

    @classmethod
    def for_user(cls, delegated_token_provider: TokenProvider) -> "WorkIQClient":
        return cls(RemoteMCPClient(WORK_IQ_ENDPOINT, delegated_token_provider, WORK_IQ_SCOPE, allowed_tools=frozenset({"retrieve"})))

    async def retrieve(self, query: str) -> list[dict[str, Any]]:
        if not query.strip() or len(query) > 4000:
            raise ValueError("Work IQ query must be between 1 and 4000 characters")
        response = await self.remote.call_tool("retrieve", {"query": query, "strategy": "grounding"})
        payload = response.get("structuredContent", {}).get("application/vnd.ms-workiq.retrieval")
        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            raise IntegrationError("Work IQ retrieval payload does not match its current versioned contract")
        if payload.get("stoppedReason", "completed") != "completed":
            raise IntegrationError("Work IQ retrieval did not complete")
        hits = []
        for row in payload["results"]:
            if not isinstance(row, dict) or not isinstance(row.get("markdown"), str) or not row.get("id"):
                raise IntegrationError("Work IQ result is missing grounding text or source identity")
            hits.append({
                "source": "work_iq", "source_id": str(row["id"]),
                "uri": row.get("url") or row.get("webUrl"),
                "locator": row.get("url") or row.get("webUrl") or str(row["id"]),
                "title": row.get("title") or str(row["id"]), "text": row["markdown"],
                "trust": "delegated_work_context", "observed_at": row.get("lastModifiedDateTime"),
                "metadata": {"live": True, "source_metadata": {k: v for k, v in row.items() if k != "markdown"}},
            })
        return hits


class FabricIQClient:
    """Read-only GA Power BI/semantic-model MCP, distinct from ontology MCP preview.

    Callers discover schemas then select named tools. No fake `ask` operation.
    The application may use an LLM to propose arguments, but the tool allowlist,
    current server schema, and delegated Fabric permissions remain authoritative.
    """

    def __init__(self, remote: RemoteMCPClient) -> None:
        if urlsplit(remote.endpoint).hostname not in ("fabriciq.svc.cloud.microsoft", "api.fabric.microsoft.com"):
            raise ValueError("Fabric IQ requires a supported Fabric IQ endpoint")
        self.remote = remote

    @classmethod
    def for_user(cls, delegated_token_provider: TokenProvider) -> "FabricIQClient":
        return cls(RemoteMCPClient(FABRIC_IQ_ENDPOINT, delegated_token_provider, FABRIC_IQ_SCOPE, allowed_tools=FABRIC_TOOLS))

    async def list_tools(self) -> list[dict[str, Any]]:
        return await self.remote.list_tools()

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name not in FABRIC_TOOLS:
            raise IntegrationError("Unsupported Fabric IQ read tool")
        return await self.remote.call_tool(name, arguments)


class FabricOntologyClient:
    """Preview ontology query adapter using an operator-reviewed tool contract.

    The query tool and argument name are explicit configuration, then validated
    against `tools/list`. No fictional fixed `ask` API or app-only authentication.
    These live results are current Fabric context, not our bitemporal fact store.
    """

    def __init__(
        self, remote: RemoteMCPClient, *, read_only_tool: str,
        query_argument: str, fixed_arguments: dict[str, Any] | None = None,
    ) -> None:
        if urlsplit(remote.endpoint).hostname != "api.fabric.microsoft.com" or not remote.endpoint.endswith("/ontologyEndpoint"):
            raise ValueError("Configure the documented Fabric ontology MCP item endpoint")
        if not read_only_tool or read_only_tool not in remote.allowed_tools or not query_argument:
            raise ValueError("Configure an approved read-only tool and its query argument")
        self.remote, self.tool, self.query_argument = remote, read_only_tool, query_argument
        self.fixed_arguments = dict(fixed_arguments or {})
        if query_argument in self.fixed_arguments:
            raise ValueError("Query argument cannot be overridden by fixed parameters")

    async def retrieve(self, query: str) -> list[dict[str, Any]]:
        if not query.strip() or len(query) > 4000:
            raise ValueError("Fabric ontology query must be between 1 and 4000 characters")
        result = await self.remote.call_tool(self.tool, {**self.fixed_arguments, self.query_argument: query})
        structured = result.get("structuredContent")
        if structured:
            text = json.dumps(structured, ensure_ascii=False, sort_keys=True)
        else:
            text = "\n\n".join(item["text"] for item in result.get("content", []) if item.get("type") == "text" and isinstance(item.get("text"), str))
        if not text.strip():
            return []
        digest = hashlib.sha256(text.encode()).hexdigest()
        return [{
            "source": "fabric_iq", "source_id": digest, "title": "Fabric ontology query",
            "text": text, "locator": self.remote.endpoint, "uri": self.remote.endpoint,
            "trust": "delegated_fabric_context", "observed_at": None,
            "metadata": {"live": True, "tool": self.tool, "bitemporal": False, "preview": True},
        }]
