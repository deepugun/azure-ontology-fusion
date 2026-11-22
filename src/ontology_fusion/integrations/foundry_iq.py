"""Read-only Foundry IQ knowledge-base retrieval with source-level evidence.

The knowledge base and optional graph are provisioned/configured outside this
application. Retrieval is never an authoritative canonical-fact commit.
"""
from __future__ import annotations

import json
import re
from typing import Any

from .http import IntegrationError, SafeHTTP, TokenProvider

SEARCH_SCOPE = "https://search.azure.com/.default"
GA_API = "2026-10-01"
PREVIEW_API = "2026-11-01-preview"
_KB_NAME = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}$")


class FoundryIQClient:
    """Bounded extractive retrieval; Retriever 1 is configured on the KB itself.

    `preview=True` opts into the 2026-11 preview REST contract. A model and
    Retriever 1 must already be configured on that knowledge base; setting a
    preview API version alone does not activate a retrieval model.
    """

    def __init__(self, endpoint: str, knowledge_base: str, token_provider: TokenProvider,
                 *, preview: bool = False, user_token_provider: TokenProvider | None = None,
                 transport: SafeHTTP | None = None):
        if not _KB_NAME.fullmatch(knowledge_base):
            raise ValueError("Invalid knowledge-base name")
        self.knowledge_base = knowledge_base
        self.api_version = PREVIEW_API if preview else GA_API
        self.user_token_provider = user_token_provider
        self.transport = transport or SafeHTTP(
            endpoint, token_provider, SEARCH_SCOPE, allowed_hosts=(".search.windows.net",),
            attempts=1, max_response_bytes=2 * 1024 * 1024)

    def close(self) -> None:
        self.transport.close()

    def retrieve(self, query: str) -> list[dict[str, Any]]:
        if not query.strip() or len(query) > 4000:
            raise ValueError("Foundry IQ query must contain 1–4000 characters")
        headers: dict[str, str] = {}
        if self.user_token_provider:
            user_token = self.user_token_provider(SEARCH_SCOPE)
            if not user_token:
                raise PermissionError("User authorization required for permission-aware retrieval")
            headers["x-ms-query-source-authorization"] = user_token
        # Extractive mode prevents the KB from fabricating uncited synthesis.
        payload = {"intents": [{"type": "semantic", "search": query}],
                   "outputMode": "extractiveData",
                   "retrievalReasoningEffort": {"kind": "minimal"}}
        path = f"/knowledgebases/{self.knowledge_base}/retrieve?api-version={self.api_version}"
        response = self.transport.request("POST", path, json=payload, headers=headers,
                                          expected=(200, 401, 403), retry_safe=False)
        if response.status_code in (401, 403):
            raise PermissionError("Foundry IQ denied access to this knowledge source")
        data = self.transport.object(response)
        references = data.get("references")
        if not isinstance(references, list):
            raise IntegrationError("Foundry IQ did not return source references")
        by_id = {str(r["id"]): r for r in references if isinstance(r, dict) and "id" in r}
        hits: list[dict[str, Any]] = []
        for message in data.get("response", []):
            if not isinstance(message, dict):
                raise IntegrationError("Invalid Foundry IQ response message")
            for part in message.get("content", []):
                if not isinstance(part, dict) or part.get("type") != "text":
                    continue
                try:
                    chunks = json.loads(part["text"])
                except (ValueError, KeyError, TypeError) as exc:
                    raise IntegrationError("Foundry IQ returned invalid extractive data") from exc
                if not isinstance(chunks, list):
                    raise IntegrationError("Foundry IQ extractive data is not an array")
                for chunk in chunks[:20]:
                    if not isinstance(chunk, dict):
                        raise IntegrationError("Foundry IQ chunk is not an object")
                    ref_id = str(chunk.get("ref_id", ""))
                    ref = by_id.get(ref_id)
                    if ref is None:
                        # Do not promote unreferenced retrieved text into grounding.
                        raise IntegrationError("Foundry IQ chunk has no retained reference")
                    content = chunk.get("content")
                    if not isinstance(content, str) or not content.strip():
                        continue
                    source_id = str(ref.get("docKey") or ref_id)
                    hits.append({"source": "foundry_iq", "source_id": source_id,
                                 "title": str(chunk.get("title") or source_id),
                                 "text": content[:12000],
                                 "locator": str(ref.get("citationUrl") or source_id),
                                 "metadata": {"reference_id": ref_id, "kind": ref.get("type"),
                                              "live": True, "preview": self.api_version == PREVIEW_API}})
        return hits[:10]
