"""Immutable application artifacts. Local storage and Azure adapters share this interface."""
from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
from typing import Protocol

from .contracts import digest


def safe_key(key: str) -> str:
    p = PurePosixPath(key)
    if not key or p.is_absolute() or ".." in p.parts or "\\" in key or any(ord(c) < 32 for c in key):
        raise ValueError("invalid artifact key")
    return str(p)


class Archive(Protocol):
    def put_immutable(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> dict: ...
    def read(self, key: str) -> bytes: ...


class LocalArchive:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        path = (self.root / safe_key(key)).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("artifact escaped root")
        return path

    def put_immutable(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> dict:
        import os
        import tempfile
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".artifact-")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            try:
                # Atomic no-replace publish; the final name never exposes a partial write.
                os.link(temporary, path)
            except FileExistsError:
                if path.read_bytes() != data:
                    raise ValueError("immutable artifact key already has different bytes") from None
        finally:
            Path(temporary).unlink(missing_ok=True)
        return {"key": key, "sha256": digest(data), "size": len(data), "content_type": content_type}

    def read(self, key: str) -> bytes:
        return self._path(key).read_bytes()


def put_json(archive: Archive, key: str, value) -> dict:
    return archive.put_immutable(key, json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False).encode(), "application/json")


def read_json(archive: Archive, key: str):
    return json.loads(archive.read(key))
