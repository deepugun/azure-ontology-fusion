"""Explicit steward review of a recurring, evidence-backed GL assessment method."""
from dataclasses import asdict
from typing import Literal

from fastapi import Depends, HTTPException
from pydantic import Field, model_validator

from .api_responses import FactScope
from .archive import put_json
from .contracts import Contract, digest
from .guideline_decisions import Rationale, Sha256, load_decision_receipt
from .pipeline import read_optional, scope_prefix, scoped
from .temporal import iso


class PatternSources(Contract):
    decision_sha256s: list[Sha256] = Field(min_length=2, max_length=8)

    @model_validator(mode="after")
    def distinct_receipts(self):
        if len(set(self.decision_sha256s)) != len(self.decision_sha256s):
            raise ValueError("Each decision receipt must be supplied only once")
        return self


class PatternReview(PatternSources):
    disposition: Literal["accept", "reject"]
    rationale: Rationale


class PatternSupport(Contract):
    decision_sha256: Sha256
    approved_at: str
    rule_sha256: Sha256
    guideline_sha256: Sha256 | None
    assessment_basis_sha256: Sha256
    limit_evidence_basis_sha256: Sha256
    outcome: Literal["meets_minimum", "below_minimum"]


class PatternSummary(Contract):
    format: Literal["gl-assessment-pattern-candidate/v1"] = "gl-assessment-pattern-candidate/v1"
    scope: FactScope
    rule_family: Literal["gl-each-occurrence-minimum/v2"] = "gl-each-occurrence-minimum/v2"
    authority: Literal["caller_what_if", "steward_catalog"]
    meets_minimum_count: int
    below_minimum_count: int
    supporting_decisions: list[PatternSupport] = Field(min_length=2, max_length=8)


class PatternCandidate(Contract):
    candidate_sha256: Sha256
    summary: PatternSummary


class ReviewedPattern(Contract):
    candidate: PatternCandidate
    disposition: Literal["accept", "reject"]
    rationale: Rationale
    reviewer: str
    reviewed_at: str


class PatternReceipt(Contract):
    review_sha256: Sha256
    review: ReviewedPattern


def _scope(p, kb, submission):
    scope = scoped(p, kb, submission, "Knowledge.Read")
    p.require("Fact.Approver", kb)
    return scope


def _candidate(pipeline, scope, pins):
    supports = []
    seen_anchors = set()
    authorities = set()
    for pin in sorted(pins):
        receipt = load_decision_receipt(pipeline, scope, pin, replay=True)
        report = receipt.decision.assessment
        rule = report.rule
        authorities.add(rule.authority)
        if len(authorities) != 1:
            raise HTTPException(409, "A pattern must keep catalog and caller-supplied rule authority separate.")
        # A different reviewer, cutoff, fact version or document alias can still refer to the same observation.
        limit = next(f for f in report.inputs if f["slot"]["predicate"] == rule.limit_predicate)
        anchors = {digest([item.get("source_kind", "document"), item["sha256"], item["locator"]])
                   for item in limit["evidence"]}
        if not anchors or seen_anchors.intersection(anchors):
            raise HTTPException(409, "These decisions share limit evidence or lack distinct observed support.")
        seen_anchors.update(anchors)
        supports.append(PatternSupport(decision_sha256=pin, approved_at=receipt.decision.approved_at, rule_sha256=report.rule_sha256,
                                       guideline_sha256=getattr(rule, "guideline_sha256", None),
                                       assessment_basis_sha256=report.basis_sha256,
                                       limit_evidence_basis_sha256=digest(sorted(anchors)), outcome=report.outcome))
    meets = sum(item.outcome == "meets_minimum" for item in supports)
    summary = PatternSummary(scope=asdict(scope), authority=authorities.pop(), supporting_decisions=supports,
                             meets_minimum_count=meets, below_minimum_count=len(supports) - meets)
    return PatternCandidate(candidate_sha256=digest(summary.model_dump()), summary=summary)


def _stored(pipeline, scope, sha):
    key = f"{scope_prefix(scope)}/patterns/gl-minimum-limit/reviews/{sha}.json"
    try:
        raw = read_optional(pipeline.archive, key)
        if raw is None:
            return None
        receipt = PatternReceipt.model_validate(raw)
        review = receipt.review
        if (raw != receipt.model_dump() or receipt.review_sha256 != digest(review.model_dump())
                or review.reviewed_at != iso(review.reviewed_at) or review.candidate.summary.scope != asdict(scope)
                or any(item.approved_at > review.reviewed_at for item in review.candidate.summary.supporting_decisions)
                or review.candidate.candidate_sha256 != sha or digest(review.candidate.summary.model_dump()) != sha):
            raise ValueError("Invalid pattern receipt")
    except (ValueError, TypeError, KeyError):
        raise HTTPException(409, "The stored pattern review failed its scope or integrity checks.") from None
    return receipt


def register_reasoning_patterns(app, runtime, principal):
    path = "/knowledge/{knowledge_base}/submissions/{submission_id}/patterns/gl-minimum-limit"

    @app.post(path + "/preview", operation_id="preview_gl_reasoning_pattern", response_model=PatternCandidate)
    def preview(knowledge_base: str, submission_id: str, body: PatternSources, p=Depends(principal)):
        """Replay pinned decisions and summarize the repeated GL comparison without writing a candidate."""
        scope = _scope(p, knowledge_base, submission_id)
        return _candidate(runtime.pipeline, scope, body.decision_sha256s)

    @app.post(path + "/{candidate_sha256}/review", operation_id="review_gl_reasoning_pattern",
              status_code=201, response_model=PatternReceipt)
    def review(knowledge_base: str, submission_id: str, candidate_sha256: Sha256, body: PatternReview,
               p=Depends(principal)):
        """Record the steward's first disposition and rationale for the exact reproducible candidate."""
        scope = _scope(p, knowledge_base, submission_id)
        p.require("Ontology.Steward", knowledge_base)
        pipeline = runtime.pipeline
        candidate = _candidate(pipeline, scope, body.decision_sha256s)
        if candidate.candidate_sha256 != candidate_sha256:
            raise HTTPException(409, "The submitted evidence does not reproduce the selected candidate.")
        key = f"{scope_prefix(scope)}/patterns/gl-minimum-limit/reviews/{candidate_sha256}.json"
        existing = _stored(pipeline, scope, candidate_sha256)
        if existing is None:
            reviewed_at = iso(pipeline.clock())
            if any(item.approved_at > reviewed_at for item in candidate.summary.supporting_decisions):
                raise HTTPException(409, "A pattern review cannot predate its supporting decisions.")
            record = ReviewedPattern(candidate=candidate, disposition=body.disposition, rationale=body.rationale,
                                     reviewer=p.subject_id, reviewed_at=reviewed_at)
            receipt = PatternReceipt(review=record, review_sha256=digest(record.model_dump()))
            try:
                put_json(pipeline.archive, key, receipt.model_dump())
                return receipt
            except Exception:
                # Preserve the first reviewer and timestamp, including a timeout after successful storage.
                existing = _stored(pipeline, scope, candidate_sha256)
                if existing is None:
                    raise
        if (existing.review.reviewer, existing.review.disposition, existing.review.rationale) != (
                p.subject_id, body.disposition, body.rationale):
            raise HTTPException(409, "This candidate already has a different immutable review.")
        return existing

    @app.get(path + "/{candidate_sha256}/review", operation_id="get_gl_reasoning_pattern_review",
             response_model=PatternReceipt)
    def get_review(knowledge_base: str, submission_id: str, candidate_sha256: Sha256, p=Depends(principal)):
        """Retrieve a scoped, reviewed pattern and confirm its referenced decisions still reproduce it."""
        scope = _scope(p, knowledge_base, submission_id)
        stored = _stored(runtime.pipeline, scope, candidate_sha256)
        if stored is None:
            raise HTTPException(404, "Pattern review was not found.")
        pins = [support.decision_sha256 for support in stored.review.candidate.summary.supporting_decisions]
        if _candidate(runtime.pipeline, scope, pins) != stored.review.candidate:
            raise HTTPException(409, "Referenced decisions do not reproduce this pattern review.")
        return stored
