"""Publish and use an explicitly pinned, steward-approved GL minimum for one knowledge base."""
from decimal import Decimal
import json
from typing import Annotated, Literal

from fastapi import Depends, HTTPException
from pydantic import Field, StringConstraints, field_validator, model_validator

from .archive import put_json
from .contracts import Contract, digest, identifier
from .evidence_api import Sha256, _missing_artifact_errors
from .guideline_assessment import CatalogMinimumLimitAssessment, assess_minimum_limit, minimum_rule
from .pipeline import read_optional, scoped
from .temporal import Scope, iso


class ThresholdDefinition(Contract):
    policy_reference: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]
    policy_version: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    rule_version: Literal[2] = 2
    minimum_usd: str = Field(pattern=r"^(0|[1-9][0-9]{0,14})(\.[0-9]{1,2})?$", max_length=18)
    valid_from: str = Field(max_length=64)
    valid_to: str | None = Field(default=None, max_length=64)

    @field_validator("minimum_usd")
    @classmethod
    def decimal_amount(cls, value):
        return format(Decimal(value), ".2f")

    @field_validator("valid_from", "valid_to")
    @classmethod
    def utc_boundary(cls, value):
        return iso(value) if value is not None else None

    @model_validator(mode="after")
    def nonempty_interval(self):
        if self.valid_to is not None and self.valid_to <= self.valid_from:
            raise ValueError("Choose a nonempty business interval")
        return self


class GuidelineDraft(Contract):
    tenant_id: str
    knowledge_base: str
    definition: ThresholdDefinition
    definition_sha256: Sha256


class PublishGuideline(Contract):
    definition: ThresholdDefinition
    expected_definition_sha256: Sha256
    rationale: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=2000)]


class PublishedGuideline(GuidelineDraft):
    reviewer: str
    approved_at: str
    rationale: str
    guideline_sha256: Sha256


class WithdrawGuideline(Contract):
    rationale: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=2000)]


class GuidelineWithdrawal(WithdrawGuideline):
    tenant_id: str
    knowledge_base: str
    guideline_sha256: Sha256
    reviewer: str
    withdrawn_at: str
    withdrawal_sha256: Sha256


class GuidelineTimes(Contract):
    valid_at: str = Field(max_length=64)
    known_at: str = Field(max_length=64)


def _draft(tenant, kb, definition):
    body = {"tenant_id": identifier(tenant), "knowledge_base": identifier(kb), "definition": definition.model_dump()}
    return GuidelineDraft(**body, definition_sha256=digest(body))


def _prefix(tenant, kb):
    return f"tenants/{identifier(tenant)}/knowledge/{identifier(kb)}/guidelines/gl-minimum-limit"


def _load(archive, path, tenant, kb, *, pin=None):
    try:
        raw = read_optional(archive, path)
        if raw is None:
            return None
        release = PublishedGuideline.model_validate(raw)
        if (release.tenant_id != tenant or release.knowledge_base != kb
                or release.definition_sha256 != _draft(tenant, kb, release.definition).definition_sha256
                or release.guideline_sha256 != digest(release.model_dump(exclude={"guideline_sha256"}))
                or (pin is not None and release.guideline_sha256 != pin)
                or release.approved_at != iso(release.approved_at)):
            raise ValueError("invalid release")
        return release
    except (ValueError, TypeError):
        raise HTTPException(409, "Stored guideline failed integrity verification.") from None


def _published(archive, tenant, kb, sha):
    key = f"{_prefix(tenant, kb)}/releases/{sha}.json"
    release = _load(archive, key, tenant, kb, pin=sha)
    if release is None:
        raise HTTPException(404, "Guideline release was not found.")
    return release


def _withdrawal_key(release):
    return f"{_prefix(release.tenant_id, release.knowledge_base)}/withdrawals/{release.guideline_sha256}.json"


def _withdrawal(archive, release) -> GuidelineWithdrawal | None:
    try:
        data = archive.read(_withdrawal_key(release))
    except _missing_artifact_errors():
        return None
    try:
        raw = json.loads(data)
        record = GuidelineWithdrawal.model_validate(raw)
        packet = record.model_dump(exclude={"withdrawal_sha256"})
        if (raw != record.model_dump() or record.withdrawal_sha256 != digest(packet)
                or (record.tenant_id, record.knowledge_base, record.guideline_sha256)
                != (release.tenant_id, release.knowledge_base, release.guideline_sha256)
                or iso(record.withdrawn_at) != record.withdrawn_at or record.withdrawn_at < release.approved_at):
            raise ValueError("invalid withdrawal")
    except (ValueError, TypeError):
        raise HTTPException(409, "Stored guideline withdrawal failed integrity verification.") from None
    return record


def resolve_guideline(pipeline, scope: Scope, sha: str, valid: str, known: str) -> PublishedGuideline:
    release = _published(pipeline.archive, scope.tenant_id, scope.knowledge_base_id, sha)
    valid, known = iso(valid), iso(known)
    if (release.approved_at > known or valid < release.definition.valid_from
            or (release.definition.valid_to is not None and valid >= release.definition.valid_to)):
        raise HTTPException(409, "The selected guideline was unavailable at the requested times.")
    withdrawal = _withdrawal(pipeline.archive, release)
    if withdrawal is not None and withdrawal.withdrawn_at <= known:
        raise HTTPException(409, "The selected guideline had been withdrawn by the requested recorded time.")
    return release


def assess_catalog_guideline(runtime, principal, knowledge_base: str, submission_id: str,
                             guideline_sha256: Sha256, times: GuidelineTimes) -> CatalogMinimumLimitAssessment:
    scope = scoped(principal, knowledge_base, submission_id, "Knowledge.Read")
    valid, known = iso(times.valid_at), iso(times.known_at)
    pipeline = runtime.pipeline
    release = resolve_guideline(pipeline, scope, guideline_sha256, valid, known)
    rule = minimum_rule(release.definition.minimum_usd, guideline_sha256=guideline_sha256)
    return assess_minimum_limit(pipeline, scope, valid, known, rule)


def register_guideline_catalog(app, runtime, principal):
    path = "/knowledge/{knowledge_base}/guidelines/gl-minimum-limit"

    @app.post(path + "/preview", operation_id="preview_gl_guideline", response_model=GuidelineDraft)
    def preview(knowledge_base: str, body: ThresholdDefinition, p=Depends(principal)):
        """Review the normalized organizational threshold and the exact digest required to publish it."""
        p.require("Ontology.Steward", knowledge_base)
        return _draft(p.tenant_id, knowledge_base, body)

    @app.post(path + "/releases", operation_id="publish_gl_guideline", response_model=PublishedGuideline, status_code=201)
    def publish(knowledge_base: str, body: PublishGuideline, p=Depends(principal)):
        """Attest a scoped threshold and its applicability interval against the reviewed digest."""
        p.require("Ontology.Steward", knowledge_base)
        draft = _draft(p.tenant_id, knowledge_base, body.definition)
        if draft.definition_sha256 != body.expected_definition_sha256:
            raise HTTPException(409, "The submitted guideline differs from the reviewed definition.")
        pipeline = runtime.pipeline
        prefix = _prefix(p.tenant_id, knowledge_base)
        # One named policy edition can bind only one definition within this KB.
        edition = digest([draft.definition.policy_reference, draft.definition.policy_version])
        edition_key = f"{prefix}/editions/{edition}.json"
        binding = {"definition_sha256": draft.definition_sha256}
        try:
            put_json(pipeline.archive, edition_key, binding)
        except Exception:
            existing_binding = read_optional(pipeline.archive, edition_key)
            if existing_binding is None:
                raise
            if existing_binding != binding:
                raise HTTPException(409, "This policy edition is bound to a different definition.") from None
        key = f"{prefix}/approvals/{draft.definition_sha256}.json"
        packet = {**draft.model_dump(), "reviewer": p.subject_id, "approved_at": iso(pipeline.clock()),
                  "rationale": body.rationale}
        release = PublishedGuideline(**packet, guideline_sha256=digest(packet))
        # Concurrent reviewers must agree on the first attestation and its server-assigned timestamp.
        try:
            put_json(pipeline.archive, key, release.model_dump())
        except Exception:
            existing = _load(pipeline.archive, key, p.tenant_id, knowledge_base)
            if existing is None:
                raise
            if (existing.definition_sha256, existing.reviewer, existing.rationale) != (
                    draft.definition_sha256, p.subject_id, body.rationale):
                raise HTTPException(409, "This definition already has a different approval.") from None
            release = existing
        put_json(pipeline.archive, f"{prefix}/releases/{release.guideline_sha256}.json", release.model_dump())
        return release

    @app.get(path + "/releases/{guideline_sha256}", operation_id="get_gl_guideline", response_model=PublishedGuideline)
    def get_release(knowledge_base: str, guideline_sha256: Sha256, p=Depends(principal)):
        """Read the policy reference, effective interval and steward approval for one release."""
        p.require("Knowledge.Read", knowledge_base)
        return _published(runtime.pipeline.archive, p.tenant_id, knowledge_base, guideline_sha256)

    @app.post(path + "/releases/{guideline_sha256}/withdraw", operation_id="withdraw_gl_guideline", status_code=201)
    def withdraw(knowledge_base: str, guideline_sha256: Sha256, body: WithdrawGuideline,
                 p=Depends(principal)) -> GuidelineWithdrawal:
        """Withdraw this exact edition at the server's recorded time. Replacements require explicit withdrawal."""
        p.require("Ontology.Steward", knowledge_base)
        pipeline = runtime.pipeline
        release = _published(pipeline.archive, p.tenant_id, knowledge_base, guideline_sha256)
        record = _withdrawal(pipeline.archive, release)
        if record is None:
            now = iso(pipeline.clock())
            if now < release.approved_at:
                raise HTTPException(409, "Withdrawal cannot precede the recorded approval.")
            packet = {"tenant_id": p.tenant_id, "knowledge_base": knowledge_base, "guideline_sha256": guideline_sha256,
                      "reviewer": p.subject_id, "withdrawn_at": now, "rationale": body.rationale}
            record = GuidelineWithdrawal(**packet, withdrawal_sha256=digest(packet))
            try:
                put_json(pipeline.archive, _withdrawal_key(release), record.model_dump())
            except Exception:
                record = _withdrawal(pipeline.archive, release)
                if record is None:
                    raise
        if (record.reviewer, record.rationale) != (p.subject_id, body.rationale):
            raise HTTPException(409, "This release already has a different immutable withdrawal.")
        return record

    @app.get(path + "/releases/{guideline_sha256}/withdrawal", operation_id="get_gl_guideline_withdrawal")
    def get_withdrawal(knowledge_base: str, guideline_sha256: Sha256, p=Depends(principal)) -> GuidelineWithdrawal:
        """Read the steward, recorded time and rationale for withdrawal of a pinned edition."""
        p.require("Knowledge.Read", knowledge_base)
        archive = runtime.pipeline.archive
        release = _published(archive, p.tenant_id, knowledge_base, guideline_sha256)
        record = _withdrawal(archive, release)
        if record is None:
            raise HTTPException(404, "No withdrawal was recorded for this guideline release.")
        return record

    @app.post("/knowledge/{knowledge_base}/submissions/{submission_id}/assessments/gl-guidelines/{guideline_sha256}",
              operation_id="assess_published_gl_guideline", response_model=CatalogMinimumLimitAssessment)
    def assess_release(knowledge_base: str, submission_id: str, guideline_sha256: Sha256,
                       body: GuidelineTimes, p=Depends(principal)):
        """Compare approved facts with the named guideline at its effective and recorded times."""
        return assess_catalog_guideline(runtime, p, knowledge_base, submission_id, guideline_sha256, body)
