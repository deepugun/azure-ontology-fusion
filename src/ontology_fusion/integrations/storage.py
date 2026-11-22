"""Immutable raw/evidence exports to existing Blob and OneLake file stores."""

from __future__ import annotations

import hashlib
from pathlib import PurePosixPath
from typing import Any

from .http import IntegrationError, validate_endpoint


def safe_path(path: str) -> str:
    parts = PurePosixPath(path).parts
    if not path or path.startswith("/") or "\\" in path or any(p in (".", "..") for p in path.split("/")) or "//" in path:
        raise ValueError("Artifact path must be a non-empty relative path without traversal")
    if not parts or len(path) > 1024:
        raise ValueError("Invalid artifact path")
    return path


def handle(uri: str, data: bytes, content_type: str) -> dict[str, Any]:
    return {"uri": uri, "sha256": hashlib.sha256(data).hexdigest(), "size_bytes": len(data), "content_type": content_type}


class AzureBlobStore:
    def __init__(self, service_client: Any, container: str) -> None:
        if not container or "/" in container:
            raise ValueError("An existing Blob container is required")
        self.client, self.container = service_client, container

    @classmethod
    def from_account_url(cls, account_url: str, container: str, credential: Any) -> "AzureBlobStore":
        from azure.storage.blob import BlobServiceClient
        validate_endpoint(account_url, (".blob.core.windows.net",))
        return cls(BlobServiceClient(account_url, credential=credential), container)

    def put(self, path: str, data: bytes, content_type: str = "application/octet-stream") -> dict[str, Any]:
        from azure.core.exceptions import ResourceExistsError
        from azure.storage.blob import ContentSettings

        safe_path(path)
        if len(data) > 50 * 1024 * 1024:
            raise ValueError("Artifact exceeds 50 MiB application limit")
        blob = self.client.get_blob_client(container=self.container, blob=path)
        digest = hashlib.sha256(data).hexdigest()
        try:
            blob.upload_blob(data, overwrite=False, metadata={"sha256": digest}, content_settings=ContentSettings(content_type=content_type))
        except ResourceExistsError:
            props = blob.get_blob_properties()
            if props.size != len(data):
                raise IntegrationError("Immutable artifact already exists with different bytes") from None
            if hashlib.sha256(blob.download_blob().readall()).hexdigest() != digest:
                raise IntegrationError("Immutable artifact already exists with different bytes") from None
        return handle(blob.url, data, content_type)

    put_immutable = put

    def read(self, path: str) -> bytes:
        safe_path(path)
        blob = self.client.get_blob_client(container=self.container, blob=path)
        if blob.get_blob_properties().size > 50 * 1024 * 1024:
            raise IntegrationError("Stored artifact exceeds application download limit")
        result = blob.download_blob().readall()
        if len(result) > 50 * 1024 * 1024:
            raise IntegrationError("Stored artifact exceeds application download limit")
        return result


class OneLakeFiles:
    """File landing zone, not an automatic Delta-table registration operation.

    Inject an existing workspace filesystem client. `lakehouse_path` may be the
    stable item GUID or a name ending in `.Lakehouse`; data is written under Files.
    Fabric notebook code promotes these staged records into Delta tables.
    """

    def __init__(self, filesystem_client: Any, lakehouse_path: str) -> None:
        safe_path(lakehouse_path)
        if "/" in lakehouse_path:
            raise ValueError("Configure one Lakehouse item path")
        self.client, self.base = filesystem_client, f"{lakehouse_path}/Files"

    def put(self, path: str, data: bytes, content_type: str = "application/octet-stream") -> dict[str, Any]:
        from azure.core.exceptions import ResourceExistsError
        from azure.storage.filedatalake import ContentSettings

        safe_path(path)
        if len(data) > 50 * 1024 * 1024:
            raise ValueError("Artifact exceeds 50 MiB application limit")
        full_path = f"{self.base}/{path}"
        # Directory creation is application data layout, not infrastructure.
        directory_parts = full_path.split("/")[:-1]
        for depth in range(2, len(directory_parts) + 1):
            try:
                self.client.get_directory_client("/".join(directory_parts[:depth])).create_directory()
            except ResourceExistsError:
                pass
        file = self.client.get_file_client(full_path)
        try:
            file.upload_data(data, overwrite=False, content_settings=ContentSettings(content_type=content_type))
        except ResourceExistsError:
            props = file.get_file_properties()
            if props.size != len(data) or hashlib.sha256(file.download_file().readall()).digest() != hashlib.sha256(data).digest():
                raise IntegrationError("Immutable OneLake artifact already exists with different bytes") from None
        return handle(file.url, data, content_type)

    put_immutable = put

    def read(self, path: str) -> bytes:
        safe_path(path)
        file = self.client.get_file_client(f"{self.base}/{path}")
        if file.get_file_properties().size > 50 * 1024 * 1024:
            raise IntegrationError("Stored artifact exceeds application download limit")
        result = file.download_file().readall()
        if len(result) > 50 * 1024 * 1024:
            raise IntegrationError("Stored artifact exceeds application download limit")
        return result
