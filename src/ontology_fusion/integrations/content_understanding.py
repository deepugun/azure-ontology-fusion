"""Content Understanding GA 2025-11-01 application-level analyzer lifecycle.

Sources: Microsoft Learn REST content-analyzers/create-or-replace,
analyze-binary and get-result. Resource/model deployment is intentionally external.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from collections.abc import Callable
from typing import Any

import httpx

from .http import IntegrationError, SafeHTTP, TokenProvider

API_VERSION = "2025-11-01"
MAX_DOCUMENT_BYTES = 50 * 1024 * 1024
_BINARY_SIGNATURES = (
    (b"%PDF-", "application/pdf"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"II\x2a\x00", "image/tiff"),
    (b"MM\x00\x2a", "image/tiff"),
)
DEFAULT_ANALYZER = {
    "description": "Preserve document Markdown and layout for ontology-grounded extraction",
    "baseAnalyzerId": "prebuilt-document",
    "config": {"enableOcr": True, "enableLayout": True, "returnDetails": True, "tableFormat": "markdown"},
}


@dataclass(frozen=True)
class ParsedDocument:
    markdown: str
    raw_response: dict[str, Any]


def _check_document_size(content: bytes) -> None:
    if not content or len(content) > MAX_DOCUMENT_BYTES:
        raise ValueError("Document must contain between 1 byte and 50 MiB")


def markdown_from_result(result: dict[str, Any]) -> str:
    """Join all document segments, retaining the full original result separately.

    Extractor offsets refer to this joined string in Unicode code points. Original
    CU page spans are local to each content block, so they must not be used as
    offsets into the joined string without adding that block's start offset.
    """
    payload = result.get("result", result)
    contents = payload.get("contents", []) if isinstance(payload, dict) else []
    if not contents or not isinstance(contents, list):
        raise IntegrationError("Content Understanding returned no content blocks")
    parts = []
    for part in contents:
        if not isinstance(part, dict) or not isinstance(part.get("markdown"), str):
            raise IntegrationError("Content block is missing its Markdown; partial extraction rejected")
        parts.append(part["markdown"])
    markdown = "\n\n".join(parts)
    if not markdown.strip():
        raise IntegrationError("Content Understanding returned empty Markdown")
    return markdown


class ContentUnderstandingClient:
    def __init__(
        self, endpoint: str, token_provider: TokenProvider, *, client: httpx.Client | None = None,
        max_polls: int = 120, poll_interval_seconds: float = 1,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.http = SafeHTTP(
            endpoint, token_provider, "https://cognitiveservices.azure.com/.default",
            allowed_hosts=(".cognitiveservices.azure.com", ".services.ai.azure.com"),
            client=client, sleep=sleep,
        )
        if not 1 <= max_polls <= 600 or not 0 <= poll_interval_seconds <= 30:
            raise ValueError("Invalid Content Understanding polling bounds")
        self.max_polls, self.poll_interval_seconds, self.sleep = max_polls, poll_interval_seconds, sleep

    @staticmethod
    def _analyzer_id(analyzer_id: str) -> str:
        if not re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", analyzer_id):
            raise ValueError("Invalid analyzer identifier")
        return analyzer_id

    def _poll(self, operation_url: str) -> dict[str, Any]:
        # The HTTP boundary validates exact origin before transmitting a bearer.
        self.http.url(operation_url)
        if "/contentunderstanding/" not in operation_url:
            raise IntegrationError("Unexpected Content Understanding operation path")
        for _ in range(self.max_polls):
            response = self.http.request("GET", operation_url)
            payload = self.http.object(response)
            status = str(payload.get("status", "")).lower()
            if status == "succeeded":
                return payload
            if status in ("failed", "canceled", "cancelled"):
                raise IntegrationError(f"Content Understanding operation {status}")
            if status not in ("running", "notstarted", "inprogress", "creating"):
                raise IntegrationError("Unknown Content Understanding operation state")
            self.sleep(max(self.poll_interval_seconds, self.http.retry_delay(response.headers, 0)))
        raise IntegrationError("Content Understanding operation exceeded polling budget")

    def create_analyzer(self, analyzer_id: str, definition: dict[str, Any] | None = None) -> dict[str, Any]:
        """Create a versioned analyzer; an existing analyzer is never overwritten."""
        analyzer_id = self._analyzer_id(analyzer_id)
        path = f"/contentunderstanding/analyzers/{analyzer_id}?api-version={API_VERSION}"
        response = self.http.request(
            "PUT", path + "&allowReplace=false", json=definition or DEFAULT_ANALYZER,
            expected=(200, 201),
        )
        payload = self.http.object(response)
        if str(payload.get("status", "")).lower() == "ready":
            return payload
        location = response.headers.get("Operation-Location")
        if not location:
            raise IntegrationError("Analyzer creation did not return an operation location")
        self._poll(location)
        analyzer = self.http.object(self.http.request("GET", path))
        if str(analyzer.get("status", "")).lower() != "ready":
            raise IntegrationError("Analyzer did not become ready")
        return analyzer

    def analyze(self, analyzer_id: str, content: bytes, content_type: str = "application/pdf") -> dict[str, Any]:
        analyzer_id = self._analyzer_id(analyzer_id)
        _check_document_size(content)
        if content_type not in ("application/pdf", "image/png", "image/jpeg", "image/tiff", "text/plain"):
            raise ValueError("Unsupported document content type")
        response = self.http.request(
            "POST", f"/contentunderstanding/analyzers/{analyzer_id}:analyzeBinary?api-version={API_VERSION}&stringEncoding=codePoint",
            content=content, headers={"Content-Type": content_type}, expected=(202,), retry_safe=False,
        )
        location = response.headers.get("Operation-Location")
        if not location:
            raise IntegrationError("Analysis did not return an operation location")
        result = self._poll(location)
        markdown_from_result(result)
        return result

    def analyze_bytes(self, analyzer_id: str, content: bytes, content_type: str = "application/pdf") -> ParsedDocument:
        _check_document_size(content)
        content_type = content_type.partition(";")[0].strip().lower()
        if content_type == "text/markdown":
            try:
                markdown = content.decode("utf-8")
            except UnicodeDecodeError:
                raise ValueError("Markdown must use UTF-8 encoding") from None
            if not markdown.strip():
                raise ValueError("Document contains empty Markdown")
            return ParsedDocument(markdown, {"mode": "native_text", "content_type": content_type, "encoding": "utf-8"})
        if content_type == "application/octet-stream":
            for signature, media_type in _BINARY_SIGNATURES:
                if content.startswith(signature) and len(content) > len(signature):
                    content_type = media_type
                    break
            else:
                raise ValueError("Unrecognized binary document type. Supply PDF, PNG, JPEG or TIFF, or use text/markdown for UTF-8 Markdown.")
        result = self.analyze(analyzer_id, content, content_type)
        return ParsedDocument(markdown=markdown_from_result(result), raw_response=result)

    def close(self) -> None:
        self.http.close()
