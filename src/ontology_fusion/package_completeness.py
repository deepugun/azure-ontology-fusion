"""Read-only receipt verification for an explicit submission document checklist."""
from __future__ import annotations

import re
from typing import Annotated, Literal

from fastapi import Depends
from pydantic import Field, model_validator

from .contracts import Contract, digest
from .document_visibility import evidence_scope
from .evidence_api import MAX_MARKDOWN_CHARS, MAX_QUOTE_CHARS, Sha256
from .integrations.http import IntegrationError
from .pipeline import scope_prefix, scoped

try:
    from azure.core.exceptions import AzureError, ResourceNotFoundError
except ImportError:  # The local replay can run without the Azure SDK.
    _MISSING = (FileNotFoundError,)
    _UNREADABLE = (OSError, IntegrationError)
else:
    _MISSING = (FileNotFoundError, ResourceNotFoundError)
    _UNREADABLE = (OSError, IntegrationError, AzureError)


DocumentId = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$", max_length=128)]


class DocumentRunReceipt(Contract):
    run_id: Sha256
    candidate_sha256: Sha256


class RequiredFieldEvidence(Contract):
    predicate: str = Field(pattern=r"^(https?://|urn:)[^\s]+$", max_length=2048)
    expected_value: str | None = Field(default=None, max_length=2048, description="Optional exact extracted lexical value.")


class ExpectedDocument(Contract):
    document_id: DocumentId = Field(description="Exact document ID used when staging the source.")
    expected_source_sha256: Sha256 | None = Field(default=None, description="Optional independently known file digest.")
    receipt: DocumentRunReceipt | None = Field(default=None, description="Run and candidate digest from the upload response.")
    required_fields: list[RequiredFieldEvidence] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def unique_fields(self):
        if len({field.predicate for field in self.required_fields}) != len(self.required_fields):
            raise ValueError("Required field predicates must be unique")
        return self


class PackageChecklist(Contract):
    checklist: list[ExpectedDocument] = Field(min_length=1, max_length=16)

    @model_validator(mode="after")
    def unique_documents(self):
        if len({item.document_id for item in self.checklist}) != len(self.checklist):
            raise ValueError("Checklist document IDs must be unique")
        return self


class VerifiedDocumentReceipt(DocumentRunReceipt):
    source_sha256: Sha256
    staging_status: Literal["review_required", "blocked"] = Field(description="Status at staging, independent of receipt verification.")


class VerifiedFieldSpan(Contract):
    markdown_sha256: Sha256
    fact_index: int
    evidence_index: int
    start: int
    end: int
    quote: str
    value: str


class FieldEvidenceCheck(Contract):
    predicate: str
    status: Literal["verified", "not_observed", "ambiguous", "value_mismatch", "invalid_evidence", "unreadable"]
    span: VerifiedFieldSpan | None = None


class DocumentCheck(Contract):
    document_id: DocumentId
    status: Literal["verified", "no_receipt", "unknown_run", "unreadable", "mismatch"] = Field(
        description="no_receipt means no evidence was supplied. unknown_run means no run at this scope. "
                    "unreadable means the required archive content could not be read. mismatch means the receipt "
                    "does not verify the listed original source."
    )
    evidence: VerifiedDocumentReceipt | None = None
    fields: list[FieldEvidenceCheck] = Field(default_factory=list, description="Field checks run only after source verification.")


class PackageChecklistResult(Contract):
    outcome: Literal["all_listed_sources_verified", "listed_sources_unverified", "required_evidence_unverified"]
    items: list[DocumentCheck]


def _field_check(required, candidate, markdown):
    result = FieldEvidenceCheck(predicate=required.predicate, status="not_observed")
    matches = []
    for index, fact in enumerate(candidate["facts"]):
        if not isinstance(fact, dict) or not isinstance(fact.get("slot"), dict):
            result.status = "invalid_evidence"
            return result
        if fact["slot"].get("predicate") == required.predicate and fact["slot"].get("object_entity") is None:
            matches.append((index, fact))
            if len(matches) > 1:
                result.status = "ambiguous"
                return result
    if not matches:
        return result
    index, fact = matches[0]
    value = fact.get("value")
    value = value.get("value") if isinstance(value, dict) else None
    result.status = "invalid_evidence"
    evidence = fact.get("evidence")
    if not isinstance(value, str) or len(value) > 2048 or not isinstance(evidence, list):
        return result
    for i, item in enumerate(evidence):
        if not isinstance(item, dict) or (item.get("source_kind"), item.get("source_id"), item.get("sha256")) != (
                "document", candidate["document_id"], candidate["markdown_sha256"]):
            continue
        quote, locator = item.get("quote"), item.get("locator")
        if not isinstance(quote, str) or not 1 <= len(quote) <= MAX_QUOTE_CHARS or not isinstance(locator, str):
            continue
        match = re.fullmatch(r"markdown:char:(0|[1-9][0-9]{0,6})-([1-9][0-9]{0,6})", locator)
        if not match:
            continue
        start, end = (int(n) for n in match.groups())
        if end > len(markdown) or end - start != len(quote) or markdown[start:end] != quote:
            continue
        result.status = "verified" if required.expected_value in (None, value) else "value_mismatch"
        result.span = VerifiedFieldSpan(markdown_sha256=candidate["markdown_sha256"], fact_index=index,
                                       evidence_index=i, start=start, end=end, quote=quote, value=value)
        break
    return result


def _check_fields(archive, key, expected, candidate):
    try:
        data = archive.read(key)
    except _UNREADABLE:
        return [FieldEvidenceCheck(predicate=f.predicate, status="unreadable") for f in expected]
    if (len(data) <= 4 * MAX_MARKDOWN_CHARS and digest(data) == candidate.get("markdown_sha256")
            and isinstance(candidate.get("facts"), list)):
        try:
            markdown = data.decode("utf-8")
        except UnicodeDecodeError:
            pass
        else:
            if len(markdown) <= MAX_MARKDOWN_CHARS:
                return [_field_check(f, candidate, markdown) for f in expected]
    return [FieldEvidenceCheck(predicate=f.predicate, status="invalid_evidence") for f in expected]


def _check_document(pipeline, scope, allowed_documents, expected: ExpectedDocument) -> DocumentCheck:
    result = DocumentCheck(document_id=expected.document_id, status="no_receipt")
    receipt = expected.receipt
    if receipt is None:
        return result
    base = f"{scope_prefix(scope)}/runs/{receipt.run_id}"
    try:
        candidate = pipeline.candidate(scope, receipt.run_id)
    except _MISSING:
        result.status = "unknown_run"
        return result
    except _UNREADABLE:
        result.status = "unreadable"
        return result
    except (ValueError, TypeError, KeyError):
        result.status = "unknown_run" if allowed_documents is not None else "mismatch"
        return result
    if allowed_documents is not None and (not isinstance(candidate.get("document_id"), str)
                                          or candidate["document_id"] not in allowed_documents
                                          or "feedback_id" in candidate or "fabric_snapshot_key" in candidate):
        result.status = "unknown_run"
        return result
    if ("fabric_snapshot_key" in candidate or "feedback_id" in candidate
            or candidate.get("document_id") != expected.document_id
            or candidate.get("candidate_sha256") != receipt.candidate_sha256
            or candidate.get("status") not in ("blocked", "review_required")
            or candidate.get("markdown_key") != base + "/raw/content.md"
            or candidate.get("fields_key") != base + "/extracted/fields.json"):
        result.status = "mismatch"
        return result
    # The candidate is scope- and digest-checked. Never read archive paths from the request or candidate.
    try:
        raw = pipeline.archive.read(base + "/raw/source")
    except _UNREADABLE:
        result.status = "unreadable"
        return result
    if not 1 <= len(raw) <= 25 * 1024 * 1024:
        result.status = "mismatch"
        return result
    source_sha = digest(raw)
    if (source_sha != candidate.get("source_sha256")
            or (expected.expected_source_sha256 is not None and source_sha != expected.expected_source_sha256)):
        result.status = "mismatch"
        return result
    fields = []
    if expected.required_fields:
        fields = _check_fields(pipeline.archive, base + "/raw/content.md", expected.required_fields, candidate)
    return DocumentCheck(document_id=expected.document_id, status="verified", fields=fields,
                         evidence=VerifiedDocumentReceipt(**receipt.model_dump(), source_sha256=source_sha,
                                                          staging_status=candidate["status"]))


def register_package_completeness(app, runtime, principal):
    @app.post("/knowledge/{knowledge_base}/submissions/{submission_id}/package/check",
              operation_id="check_package_completeness", response_model=PackageChecklistResult,
              summary="Verify an explicit document checklist against archived source files")
    def check_package(knowledge_base: str, submission_id: str, body: PackageChecklist, p=Depends(principal)):
        """Verify only the listed document IDs and pinned original runs. A matching source establishes file receipt.
        Form classification, page completeness and fact approval require separate evidence."""
        scope = scoped(p, knowledge_base, submission_id, "Knowledge.Read")
        _, allowed = evidence_scope(p, knowledge_base, submission_id)
        if allowed is not None and any(item.document_id not in allowed for item in body.checklist):
            raise PermissionError("Access denied")
        items = [_check_document(runtime.pipeline, scope, allowed, item) for item in body.checklist]
        outcome = "all_listed_sources_verified"
        if any(item.status != "verified" for item in items):
            outcome = "listed_sources_unverified"
        elif any(field.status != "verified" for item in items for field in item.fields):
            outcome = "required_evidence_unverified"
        return PackageChecklistResult(outcome=outcome, items=items)
