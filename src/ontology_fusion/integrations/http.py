"""Small, bounded HTTP boundary. No credentials or source content in errors."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from typing import Any, Protocol
from urllib.parse import urlsplit

import httpx


class TokenProvider(Protocol):
    def __call__(self, scope: str) -> str: ...


class IntegrationError(RuntimeError):
    """A cloud contract, configuration, or availability failure."""


def azure_token_provider(credential: Any | None = None) -> TokenProvider:
    """Inject ManagedIdentityCredential in production; DefaultAzureCredential locally.

    This is for application/service operations. Work IQ and Fabric IQ MCP require
    a separate delegated user credential; never reuse this factory for them.
    """
    if credential is None:
        from azure.identity import DefaultAzureCredential

        credential = DefaultAzureCredential()

    def token(scope: str) -> str:
        return credential.get_token(scope).token

    return token


def validate_endpoint(endpoint: str, allowed_hosts: tuple[str, ...], *, allow_path: bool = False) -> str:
    parsed = urlsplit(endpoint)
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Invalid endpoint port") from exc
    if (
        parsed.scheme != "https" or not parsed.hostname
        or parsed.username or parsed.password or parsed.query or parsed.fragment
        or port not in (None, 443)
        or (not allow_path and parsed.path not in ("", "/"))
    ):
        raise ValueError("Endpoint must be HTTPS with no credentials, query, or fragment")
    host = parsed.hostname.lower()
    if not any(host == item or (item.startswith(".") and host.endswith(item)) for item in allowed_hosts):
        raise ValueError("Endpoint host is outside the configured Microsoft service allowlist")
    return endpoint.rstrip("/")


class SafeHTTP:
    """Bounded requests with same-origin bearer protection and safe retries.

    Retry GET/PUT transient failures. POST operations are not replayed after an
    ambiguous failure; the caller must reconcile the operation or retry its job.
    A retry never follows a redirect, including one to another Microsoft host.
    """

    def __init__(
        self, endpoint: str, token_provider: TokenProvider, scope: str,
        *, allowed_hosts: tuple[str, ...], client: httpx.Client | None = None,
        attempts: int = 3, max_response_bytes: int = 16 * 1024 * 1024,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.endpoint = validate_endpoint(endpoint, allowed_hosts)
        self.token_provider, self.scope = token_provider, scope
        self.client = client or httpx.Client(timeout=httpx.Timeout(60, connect=10), follow_redirects=False)
        self._owns_client = client is None
        if not 1 <= attempts <= 5 or max_response_bytes <= 0:
            raise ValueError("Invalid HTTP resource bounds")
        self.attempts, self.max_response_bytes, self.sleep = attempts, max_response_bytes, sleep

    def close(self) -> None:
        if self._owns_client:
            self.client.close()

    def url(self, path: str) -> str:
        if path.startswith("https://"):
            parsed, base = urlsplit(path), urlsplit(self.endpoint)
            if (
                (parsed.scheme, parsed.hostname, parsed.port) != (base.scheme, base.hostname, base.port)
                or parsed.username or parsed.password or parsed.fragment
            ):
                raise IntegrationError("Service returned an unsafe cross-origin operation URL")
            return path
        if not path.startswith("/") or path.startswith("//"):
            raise ValueError("Request path must be absolute within the service")
        return self.endpoint + path

    @staticmethod
    def retry_delay(headers: Mapping[str, str], attempt: int) -> float:
        try:
            return max(0, min(float(headers.get("retry-after", "")), 30))
        except ValueError:
            return min(2 ** attempt, 10)

    def request(
        self, method: str, path: str, *, json: Any = None, content: bytes | None = None,
        headers: dict[str, str] | None = None, expected: tuple[int, ...] = (200,),
        retry_safe: bool | None = None,
    ) -> httpx.Response:
        url = self.url(path)
        safe = method.upper() in ("GET", "PUT") if retry_safe is None else retry_safe
        for attempt in range(self.attempts):
            token = self.token_provider(self.scope)
            if not token:
                raise IntegrationError("No access token available for configured service")
            request_headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
            if headers:
                if any(k.lower() in ("authorization", "host") for k in headers):
                    raise ValueError("Authentication and destination headers cannot be overridden")
                request_headers.update(headers)
            try:
                with self.client.stream(
                    method, url, json=json, content=content, headers=request_headers,
                    timeout=httpx.Timeout(60, connect=10), follow_redirects=False,
                ) as response:
                    chunks, size = [], 0
                    for chunk in response.iter_bytes():
                        size += len(chunk)
                        if size > self.max_response_bytes:
                            raise IntegrationError("Service response exceeds configured size limit")
                        chunks.append(chunk)
                    result = httpx.Response(
                        response.status_code, headers=response.headers,
                        content=b"".join(chunks), request=response.request,
                    )
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                if safe and attempt + 1 < self.attempts:
                    self.sleep(min(2 ** attempt, 10))
                    continue
                raise IntegrationError("Service request failed; no ambiguous POST replay was attempted") from exc
            if result.status_code in expected:
                return result
            if safe and result.status_code in (429, 500, 502, 503, 504) and attempt + 1 < self.attempts:
                self.sleep(self.retry_delay(result.headers, attempt))
                continue
            raise IntegrationError(f"Service rejected request with HTTP {result.status_code}")
        raise IntegrationError("Service retry budget exhausted")

    @staticmethod
    def object(response: httpx.Response) -> dict[str, Any]:
        try:
            value = response.json()
        except ValueError as exc:
            raise IntegrationError("Service returned invalid JSON") from exc
        if not isinstance(value, dict):
            raise IntegrationError("Service returned a non-object response")
        return value
