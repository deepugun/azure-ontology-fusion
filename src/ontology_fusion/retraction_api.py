"""Submit and review a scoped withdrawal of an exact approved fact version."""
from __future__ import annotations

from dataclasses import asdict
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException
from pydantic import Field

from .api_responses import ApprovedFact, FactScope
from .archive import put_json
from .contracts import Contract, ReviewRecord, digest
from .pipeline import read_optional, scope_prefix, scoped
from .temporal import TemporalConflict


Sha = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$", min_length=64, max_length=64)]


class RetractionRequest(Contract):
    version_id: UUID
    reason: str = Field(min_length=10, max_length=2000)
    valid_from: str | None = Field(default=None, max_length=64, description="Defaults to the target version's start.")
    valid_to: str | None = Field(default=None, max_length=64, description="Defaults to the target version's end.")


class RetractionTarget(Contract):
    version_id: str
    version_sha256: Sha
    slot_key: Sha
    expected_revision: int
    ontology_version: str
    valid_from: str
    valid_to: str | None


class RetractionProposal(Contract):
    proposal_sha256: Sha
    proposed_by: str
    reason: str
    ontology_sha256: Sha
    scope: FactScope
    target: RetractionTarget


class RetractionReceipt(Contract):
    status: Literal["retracted", "rejected"]
    proposal_sha256: Sha
    version_id: str
    recorded_at: str
    revision: int | None
    event_id: str | None
    retained_version_ids: list[str]
    reviewer: str
    rationale: str


class RetractionReviewState(Contract):
    proposal: RetractionProposal
    decision: RetractionReceipt | None
    target_fact: ApprovedFact | None = Field(description="The originally reviewed fact for approvers with Knowledge.Read.")


def _key(scope, proposal_sha):
    return f"{scope_prefix(scope)}/retractions/{proposal_sha}/proposal.json"


def _load(pipe, scope, proposal_sha):
    proposal = read_optional(pipe.archive, _key(scope, proposal_sha))
    if proposal is None:
        raise HTTPException(404, "Retraction proposal not found")
    if not isinstance(proposal, dict) or proposal.get("scope") != asdict(scope) or digest(proposal) != proposal_sha:
        raise TemporalConflict("Retraction proposal scope or digest mismatch")
    return proposal


def register_retractions(app: FastAPI, runtime, principal):
    base = "/knowledge/{knowledge_base}/submissions/{submission_id}/retractions"
    @app.post(base, status_code=202, response_model=RetractionProposal, operation_id="propose_fact_retraction")
    def propose(knowledge_base: str, submission_id: str, request: RetractionRequest, p=Depends(principal)):
        """Stage a withdrawal for authorized review. Both business-time boundaries belong to the targeted version."""
        scope = scoped(p, knowledge_base, submission_id, "Knowledge.Ingest")
        pipe = runtime.pipeline
        reason = request.reason.strip()
        if len(reason) < 10:
            raise ValueError("A retraction requires a meaningful reason")
        target = pipe.store.plan_retraction(scope, str(request.version_id), valid_from=request.valid_from,
                                            valid_to=request.valid_to)
        proposal = {"scope": asdict(scope), "target": target, "reason": reason, "proposed_by": p.subject_id,
                    "ontology_sha256": pipe.bundle.sha256}
        proposal_sha = digest(proposal)
        put_json(pipe.archive, _key(scope, proposal_sha), proposal)
        return {"proposal_sha256": proposal_sha, **proposal}

    @app.get(base + "/{proposal_sha256}", response_model=RetractionReviewState, operation_id="get_fact_retraction")
    def get_retraction(knowledge_base: str, submission_id: str, proposal_sha256: Sha, p=Depends(principal)):
        """Inspect the pinned withdrawal and its durable decision using the approver role."""
        scope = scoped(p, knowledge_base, submission_id, "Fact.Approver")
        pipe = runtime.pipeline
        proposal = _load(pipe, scope, proposal_sha256)
        return {"proposal": {**proposal, "proposal_sha256": proposal_sha256},
                "target_fact": pipe.store.reviewed_fact(scope, proposal["target"]) if "Knowledge.Read" in p.roles else None,
                "decision": pipe.store.retraction_decision(scope, proposal_sha256)}

    @app.post(base + "/{proposal_sha256}/review", response_model=RetractionReceipt, operation_id="review_fact_retraction")
    def review(knowledge_base: str, submission_id: str, proposal_sha256: Sha, request: ReviewRecord, p=Depends(principal)):
        """Approve or reject the exact proposal. The server supplies the recording time."""
        scope = scoped(p, knowledge_base, submission_id, "Fact.Approver")
        pipe = runtime.pipeline
        if proposal_sha256 != request.candidate_sha256 or len(request.rationale.strip()) < 10:
            raise TemporalConflict("Decision must bind the exact retraction proposal with a rationale")
        proposal = _load(pipe, scope, proposal_sha256)
        return pipe.store.review_retraction(scope, proposal, decision=request.decision, rationale=request.rationale.strip(),
                                            reviewer=p.subject_id, serving_ontology_sha256=pipe.bundle.sha256, clock=pipe.clock)
