"""Read-only verification of document citations against a versioned extraction run."""
from __future__ import annotations

import re
from typing import Annotated

from fastapi import Depends, HTTPException, Path, Query
from pydantic import Field

from .contracts import Contract, digest, identifier
from .document_visibility import evidence_scope
from .pipeline import scope_prefix


MAX_MARKDOWN_CHARS = 2_000_000  # Same code-point limit as grounded_extract.
MAX_QUOTE_CHARS = 2048
MAX_CONTEXT_CHARS = 200
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$", min_length=64, max_length=64)]
Index = Annotated[int, Path(ge=0, le=2**31 - 1)]


class EvidenceQuery(Contract):
    candidate_sha256: Sha256
    context_chars: int = Field(default=80, ge=0, le=MAX_CONTEXT_CHARS)


class VerifiedEvidence(Contract):
    run_id: Sha256
    candidate_sha256: Sha256
    document_id: str
    source_sha256: Sha256
    markdown_sha256: Sha256
    fact_index: int
    evidence_index: int
    locator: str
    quote: str
    start: int
    end: int
    window_start: int
    window_end: int
    excerpt: str


def _missing_artifact_errors():
    try:
        from azure.core.exceptions import ResourceNotFoundError
    except ImportError:
        return (FileNotFoundError,)
    return FileNotFoundError, ResourceNotFoundError


def _mismatch():
    return HTTPException(409, "The archived evidence does not match the specified candidate version.")


def _at(items, index):
    if not isinstance(items, list):
        raise _mismatch()
    if index >= len(items):
        raise HTTPException(404, "The candidate does not contain the requested citation.")
    item = items[index]
    if not isinstance(item, dict):
        raise _mismatch()
    return item


def register_evidence(app, runtime, principal):
    @app.get("/knowledge/{knowledge_base}/submissions/{submission_id}/reviews/{run_id}"
             "/evidence/{fact_index}/{evidence_index}", response_model=VerifiedEvidence,
             summary="Verify a document citation in its archived Markdown",
             responses={
                 403: {"description": "The caller does not have read access to this knowledge base."},
                 404: {"description": "The scoped run or selected evidence entry does not exist."},
                 409: {"description": "The supplied digest, archived Markdown or evidence span does not match."},
             })
    def get_document_evidence(knowledge_base: str, submission_id: str, run_id: Sha256,
                              fact_index: Index, evidence_index: Index,
                              query: Annotated[EvidenceQuery, Query()], p=Depends(principal)):
        scope, allowed = evidence_scope(p, knowledge_base, submission_id)
        try:
            candidate = runtime.pipeline.candidate(scope, run_id)
        except _missing_artifact_errors():
            raise HTTPException(404, "The extraction run was not found.") from None
        except (ValueError, TypeError, KeyError):
            if allowed is not None:
                raise HTTPException(404, "The extraction run was not found.") from None
            raise _mismatch() from None
        # Verify the archived candidate's scope, integrity and source identity
        # before exposing even a mismatched-digest or unsupported-kind result.
        if allowed is not None and (
            not isinstance(candidate.get("document_id"), str) or candidate["document_id"] not in allowed
            or "fabric_snapshot_key" in candidate or "feedback_id" in candidate
        ):
            raise HTTPException(404, "The extraction run was not found.")
        if candidate.get("candidate_sha256") != query.candidate_sha256 or candidate.get("run_id") != run_id:
            raise _mismatch()
        if "fabric_snapshot_key" in candidate or "feedback_id" in candidate:
            raise HTTPException(422, "Only citations from original document extraction runs are supported.")

        # Derive the read target from the authorized scope. A stored or supplied path cannot redirect the read.
        markdown_key = f"{scope_prefix(scope)}/runs/{run_id}/raw/content.md"
        if candidate.get("markdown_key") != markdown_key:
            raise _mismatch()
        fact = _at(candidate.get("facts"), fact_index)
        evidence = _at(fact.get("evidence"), evidence_index)
        if evidence.get("source_kind") != "document":
            raise HTTPException(422, "Only document evidence has a verifiable Markdown span.")
        try:
            document_id = identifier(candidate["document_id"])
            source_sha = candidate["source_sha256"]
            if not isinstance(source_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", source_sha):
                raise _mismatch()
        except (KeyError, TypeError, ValueError):
            raise _mismatch() from None
        if evidence.get("source_id") != document_id or evidence.get("sha256") != candidate.get("markdown_sha256"):
            raise _mismatch()
        locator, quote = evidence.get("locator"), evidence.get("quote")
        match = re.fullmatch(r"markdown:char:(0|[1-9][0-9]{0,6})-([1-9][0-9]{0,6})", locator) if isinstance(locator, str) else None
        if match is None or not isinstance(quote, str) or not quote:
            raise _mismatch()
        start, end = (int(n) for n in match.groups())
        if end <= start or end > MAX_MARKDOWN_CHARS or end - start != len(quote):
            raise _mismatch()
        if len(quote) > MAX_QUOTE_CHARS:
            raise HTTPException(422, "The cited quote exceeds the verification window limit.")

        try:
            raw = runtime.pipeline.archive.read(markdown_key)
        except _missing_artifact_errors():
            raise _mismatch() from None
        if len(raw) > 4 * MAX_MARKDOWN_CHARS:
            raise HTTPException(422, "The archived Markdown exceeds the source limit.")
        if digest(raw) != evidence["sha256"]:
            raise _mismatch()
        try:
            markdown = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise _mismatch() from None
        if len(markdown) > MAX_MARKDOWN_CHARS:
            raise HTTPException(422, "The archived Markdown exceeds the source limit.")
        if end > len(markdown) or markdown[start:end] != quote:
            raise _mismatch()
        if len(quote) == len(markdown):
            raise HTTPException(422, "The citation spans the entire document.")
        left, right = max(0, start - query.context_chars), min(len(markdown), end + query.context_chars)
        if left == 0 and right == len(markdown):
            left, right = start, end
        return VerifiedEvidence(
            run_id=run_id, candidate_sha256=query.candidate_sha256, fact_index=fact_index,
            evidence_index=evidence_index, document_id=document_id, source_sha256=source_sha,
            markdown_sha256=evidence["sha256"], locator=locator, quote=quote, start=start, end=end,
            window_start=left, window_end=right, excerpt=markdown[left:right],
        )
