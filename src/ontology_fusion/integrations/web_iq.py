"""Microsoft Web IQ REST retrieval. External evidence never becomes policy fact."""

from __future__ import annotations

from typing import Any

import httpx

from .http import IntegrationError, SafeHTTP, TokenProvider


class WebIQClient:
    def __init__(self, token_provider: TokenProvider, *, client: httpx.Client | None = None, app_id: str | None = None) -> None:
        self.http = SafeHTTP(
            "https://api.microsoft.ai", token_provider, "https://api.microsoft.ai/.default",
            allowed_hosts=("api.microsoft.ai",), client=client,
        )
        self.app_id = app_id

    def search(self, query: str, *, max_results: int = 5) -> list[dict[str, Any]]:
        if not 1 <= len(query.strip()) <= 1000 or not 1 <= max_results <= 10:
            raise ValueError("Web IQ requires a query of at most 1000 characters and 1–10 results")
        path = "/v3/search/web"
        if self.app_id:
            from urllib.parse import urlencode
            path += "?" + urlencode({"APPID": self.app_id})
        response = self.http.request(
            "POST", path,
            json={"query": query, "maxResults": max_results, "contentFormat": "passage", "maxLength": 3000},
            retry_safe=True,  # retrieval is read-only, unlike CU submission or generation
        )
        body = self.http.object(response)
        rows = body.get("webResults", [])
        if not isinstance(rows, list):
            raise IntegrationError("Web IQ returned an invalid result collection")
        hits = []
        for row in rows[:max_results]:
            url, text = row.get("url"), row.get("content")
            if not isinstance(url, str) or not isinstance(text, str) or not text.strip():
                continue
            # Returned links are citation links only; this adapter does not fetch them.
            try:
                from urllib.parse import urlsplit
                p = urlsplit(url)
                if p.scheme not in ("https", "http") or not p.hostname or p.username or p.password:
                    continue
            except ValueError:
                continue
            hits.append({
                "source": "web_iq", "source_id": url, "uri": url, "locator": url,
                "title": row.get("title") or url, "text": text,
                "observed_at": row.get("crawledAt"), "trust": "external",
                "metadata": {"trace_id": body.get("traceId"), "live": True},
            })
        return hits

    def close(self) -> None:
        self.http.close()
