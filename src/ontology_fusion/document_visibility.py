"""Trusted document allowlists for the authenticated application boundary."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import json
import os
from pathlib import Path
import stat
from uuid import UUID

from .contracts import Principal, identifier
from .temporal import Scope


MAX_BYTES = 1024 * 1024


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate document access key")
        result[key] = value
    return result


def _object_id(raw):
    if not isinstance(raw, str) or str(UUID(raw)) != raw.lower():
        raise ValueError("Expected an Entra object ID")
    return raw.lower()


@dataclass(frozen=True)
class SubmissionGrants:
    submission_readers: frozenset[str]
    documents: dict[str, frozenset[str]]


def _readers(values) -> frozenset[str]:
    if not isinstance(values, list):
        raise ValueError("Expected a reader list")
    readers = frozenset(_object_id(value) for value in values)
    if len(readers) != len(values):
        raise ValueError("Duplicate reader")
    return readers


@lru_cache(maxsize=1)
def _rules(data: bytes) -> dict:
    # Cache parsed bytes only. The current file is opened for each decision.
    policy = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_keys)
    if (not isinstance(policy, dict) or set(policy) != {"version", "submissions"}
            or type(policy["version"]) is not int or policy["version"] != 1
            or not isinstance(policy["submissions"], list)):
        raise ValueError("Invalid document access format")
    result = {}
    for entry in policy["submissions"]:
        if not isinstance(entry, dict) or set(entry) != {"tenant_id", "knowledge_base", "submission_id", "submission_readers", "documents"}:
            raise ValueError("Invalid submission entry")
        key = (_object_id(entry["tenant_id"]), identifier(entry["knowledge_base"]), identifier(entry["submission_id"]))
        documents = entry["documents"]
        if key in result or not isinstance(documents, dict) or not documents:
            raise ValueError("Duplicate or empty submission entry")
        grants = {}
        for document, subjects in documents.items():
            identifier(document)
            grants[document] = _readers(subjects)
        result[key] = SubmissionGrants(_readers(entry["submission_readers"]), grants)
    return result


def load_document_access() -> dict | None:
    """Read the operator's current policy. An explicitly configured policy fails closed."""
    name = os.getenv("FUSION_DOCUMENT_ACCESS_FILE")
    if name is None:
        return None
    try:
        path = Path(name)
        if not path.is_absolute():
            raise ValueError
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise ValueError
            with open(descriptor, "rb", closefd=False) as stream:
                data = stream.read(MAX_BYTES + 1)
        finally:
            os.close(descriptor)
        if len(data) > MAX_BYTES:
            raise ValueError
        return _rules(data)
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        raise PermissionError("Document access policy unavailable") from exc


def _grants(principal: Principal, knowledge_base: str, submission_id: str, role: str):
    principal.require(role, knowledge_base)
    scope = Scope(principal.tenant_id, identifier(knowledge_base), identifier(submission_id))
    rules = load_document_access()
    if rules is None:
        return scope, None
    grants = rules.get((scope.tenant_id.lower(), knowledge_base, submission_id))
    if grants is None:
        raise PermissionError("Access denied")
    return scope, grants


def scoped(principal: Principal, knowledge_base: str, submission_id: str, role: str,
           *, document_id: str | None = None) -> Scope:
    """Require complete submission visibility for mixed reads, writes and cached runs."""
    scope, grants = _grants(principal, knowledge_base, submission_id, role)
    if document_id is not None:
        identifier(document_id)
    if grants is not None and (
        principal.subject_id.lower() not in grants.submission_readers
        or (document_id is not None and document_id not in grants.documents)
        or any(principal.subject_id.lower() not in readers for readers in grants.documents.values())
    ):
        raise PermissionError("Access denied")
    return scope


def evidence_scope(principal: Principal, knowledge_base: str, submission_id: str) -> tuple[Scope, frozenset[str] | None]:
    """Return exact allowed document IDs for the single-source verified citation reader."""
    scope, grants = _grants(principal, knowledge_base, submission_id, "Knowledge.Read")
    if grants is None:
        return scope, None
    allowed = frozenset(document for document, readers in grants.documents.items() if principal.subject_id.lower() in readers)
    if not allowed:
        raise PermissionError("Access denied")
    return scope, allowed
