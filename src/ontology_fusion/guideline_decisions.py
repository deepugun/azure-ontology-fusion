"""Immutable reviewer attestations of a specific hypothetical GL assessment."""
from __future__ import annotations

from dataclasses import asdict
import json
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException
from pydantic import Field, StringConstraints

from .api_responses import FactScope
from .archive import put_json
from .contracts import Contract, digest
from .guideline_assessment import (
    CatalogMinimumLimitAssessment, CatalogMinimumLimitRule, MinimumLimitAssessment,
    MinimumLimitRequest, assess_minimum_limit, assessment_basis, minimum_rule, replay_minimum_limit,
)
from .pipeline import scope_prefix, scoped
from .temporal import Scope, iso

Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Rationale = Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=4000)]


class ApproveGuidelineAssessment(MinimumLimitRequest):
    expected_rule_sha256: Sha256
    expected_basis_sha256: Sha256
    rationale: Rationale
    guideline_sha256: Sha256 | None = None


class GuidelineDecision(Contract):
    format: Literal["gl-assessment-attestation/v1"] = "gl-assessment-attestation/v1"
    scope: FactScope
    reviewer: str
    approved_at: str
    rationale: Rationale
    serving_ontology_version: str
    assessment: CatalogMinimumLimitAssessment | MinimumLimitAssessment


class DecisionReceipt(Contract):
    decision_sha256: Sha256
    decision: GuidelineDecision


class DecisionReplay(Contract):
    state: Literal["verified"] = "verified"
    receipt: DecisionReceipt


def _invalid():
    return HTTPException(409, "Stored decision failed its scope or integrity checks.")


def _read(archive, key: str, scope: Scope, expected: str | None = None) -> DecisionReceipt | None:
    try:
        data = archive.read(key)
    except Exception as exc:
        if isinstance(exc, FileNotFoundError) or type(exc).__name__ == "ResourceNotFoundError":
            return None
        raise
    try:
        raw = json.loads(data)
        receipt = DecisionReceipt.model_validate(raw)
        approved = iso(receipt.decision.approved_at)
    except ValueError:
        raise _invalid() from None
    decision, checksum = receipt.decision, receipt.decision_sha256
    report = decision.assessment
    rule_sha = digest(report.rule.model_dump())
    basis = assessment_basis(scope, report.valid_at, report.known_at, rule_sha, report.serving_ontology_sha256,
                             [fact["version_id"] for fact in report.inputs])
    if (digest(raw["decision"]) != checksum or digest(decision.model_dump(mode="json")) != checksum
            or (expected is not None and checksum != expected)
            or approved != decision.approved_at or report.known_at > approved
            or decision.scope != asdict(scope) or any(f["scope"] != decision.scope for f in report.inputs)
            or report.rule_sha256 != rule_sha or report.basis_sha256 != basis or report.outcome == "abstained"):
        raise _invalid()
    return receipt


def _check_catalog(pipeline, scope, rule, valid, known):
    if isinstance(rule, CatalogMinimumLimitRule):
        from .guideline_catalog import resolve_guideline
        entry = resolve_guideline(pipeline, scope, rule.guideline_sha256, valid, known)
        approved = minimum_rule(entry.definition.minimum_usd, guideline_sha256=entry.guideline_sha256)
        if approved != rule:
            raise HTTPException(409, "The supplied threshold differs from the pinned catalog guideline.")


def _reproduce(pipeline, scope, decision):
    old = decision.assessment
    _check_catalog(pipeline, scope, old.rule, old.valid_at, old.known_at)
    reproduced = replay_minimum_limit(pipeline.store, scope, old, decision.serving_ontology_version)
    if reproduced != old:
        raise HTTPException(409, "Historical facts no longer reproduce the retained assessment and its evidence.")


def _put_or_read(archive, key, scope, receipt, expected=None):
    try:
        put_json(archive, key, receipt.model_dump(mode="json"))
    except Exception:
        # An immutable write may race another approver retry or time out after the write succeeded.
        existing = _read(archive, key, scope, expected)
        if existing is None:
            raise
        return existing
    return receipt


def load_decision_receipt(pipeline, scope: Scope, checksum: str, *, replay: bool = False) -> DecisionReceipt:
    """Load a pinned GL receipt after the caller has authorized this submission."""
    key = f"{scope_prefix(scope)}/decisions/gl-minimum-limit/receipts/{checksum}.json"
    receipt = _read(pipeline.archive, key, scope, checksum)
    if receipt is None:
        raise HTTPException(404, "Decision receipt was not found.")
    if replay:
        _reproduce(pipeline, scope, receipt.decision)
    return receipt


def register_guideline_decisions(app: FastAPI, runtime, principal) -> None:
    path = "/knowledge/{knowledge_base}/submissions/{submission_id}/decisions/gl-minimum-limit"

    @app.post(path, operation_id="record_gl_guideline_decision", status_code=201)
    def record(knowledge_base: str, submission_id: str, body: ApproveGuidelineAssessment,
               p=Depends(principal)) -> DecisionReceipt:
        """Attest the exact reviewed what-if result and retain its inputs, rule and reviewer."""
        scope = scoped(p, knowledge_base, submission_id, "Knowledge.Read")
        p.require("Fact.Approver", knowledge_base)
        pipeline = runtime.pipeline
        rule = minimum_rule(body.minimum_usd, guideline_sha256=body.guideline_sha256)
        if digest(rule.model_dump()) != body.expected_rule_sha256:
            raise HTTPException(409, "The supplied minimum differs from the reviewed rule.")
        valid, known = iso(body.valid_at), iso(body.known_at)
        _check_catalog(pipeline, scope, rule, valid, known)
        command = digest([scope.key, p.subject_id, body.rationale, valid, known,
                          body.expected_rule_sha256, body.expected_basis_sha256])
        prefix = f"{scope_prefix(scope)}/decisions/gl-minimum-limit"
        key = f"{prefix}/approvals/{command}.json"
        previous = _read(pipeline.archive, key, scope)
        if previous is None:
            approved_at = iso(pipeline.clock())
            if known > approved_at:
                raise HTTPException(409, "An approval requires a recorded-time cutoff at or before the review.")
            # A fresh attestation also needs authority at its actual approval time.
            # Earlier approvals keep their decision time and remain replayable.
            _check_catalog(pipeline, scope, rule, valid, approved_at)
            report = assess_minimum_limit(pipeline, scope, valid, known, rule)
            if report.basis_sha256 != body.expected_basis_sha256 or report.outcome == "abstained":
                raise HTTPException(409, "Approval requires a conclusive assessment matching the reviewed basis.")
            decision = GuidelineDecision(scope=asdict(scope), reviewer=p.subject_id, approved_at=approved_at,
                                         rationale=body.rationale, serving_ontology_version=pipeline.bundle.profile.version,
                                         assessment=report)
            receipt = DecisionReceipt(decision=decision, decision_sha256=digest(decision.model_dump(mode="json")))
            # Reserve the approval (including its first server timestamp) before publishing the
            # content-addressed receipt. A retry can finish publishing after an interrupted write.
            receipt = _put_or_read(pipeline.archive, key, scope, receipt)
        else:
            receipt = previous
        decision = receipt.decision
        report = decision.assessment
        if ((decision.reviewer, decision.rationale, report.valid_at, report.known_at, report.rule_sha256, report.basis_sha256)
                != (p.subject_id, body.rationale, valid, known, body.expected_rule_sha256, body.expected_basis_sha256)):
            raise _invalid()
        key = f"{prefix}/receipts/{receipt.decision_sha256}.json"
        if previous is not None:
            published = _read(pipeline.archive, key, scope, receipt.decision_sha256)
            if published is not None:
                return published
            # Repair an interrupted publication only from a reproducible historical approval.
            _reproduce(pipeline, scope, receipt.decision)
        return _put_or_read(pipeline.archive, key, scope, receipt, receipt.decision_sha256)

    @app.get(path + "/{decision_sha256}", operation_id="get_gl_guideline_decision")
    def get_decision(knowledge_base: str, submission_id: str, decision_sha256: Sha256,
                     p=Depends(principal)) -> DecisionReceipt:
        """Read an approved assessment with its original evidence under the caller's current scope."""
        scope = scoped(p, knowledge_base, submission_id, "Knowledge.Read")
        return load_decision_receipt(runtime.pipeline, scope, decision_sha256)

    @app.post(path + "/{decision_sha256}/replay", operation_id="replay_gl_guideline_decision")
    def replay(knowledge_base: str, submission_id: str, decision_sha256: Sha256,
               p=Depends(principal)) -> DecisionReplay:
        """Recalculate the retained v2 rule using the original ontology identity and both historical clocks."""
        scope = scoped(p, knowledge_base, submission_id, "Knowledge.Read")
        receipt = load_decision_receipt(runtime.pipeline, scope, decision_sha256, replay=True)
        return DecisionReplay(receipt=receipt)
