"""Compile typed review steps to the existing submission transition API. Compilation is read-only."""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException
from pydantic import Field, model_validator

from .contracts import Contract, digest
from .pipeline import read_optional, scope_prefix, scoped
from .submission_workflow import (
    Rationale, Sha256, Stage, TargetStage, TRANSITIONS, WorkflowTransition, _approval_digests, _latest,
)


class ReviewPlanStep(Contract):
    stage: TargetStage
    run_id: Sha256
    candidate_sha256: Sha256
    rationale: Rationale


class ReviewPlanRequest(Contract):
    expected_version: Annotated[int, Field(strict=True, ge=0, lt=2**53 - 1)]
    expected_event_sha256: Sha256 | None
    steps: Annotated[list[ReviewPlanStep], Field(min_length=1, max_length=16)]

    @model_validator(mode="after")
    def check_tip(self):
        if (self.expected_version == 0) != (self.expected_event_sha256 is None):
            raise ValueError("Version zero takes a null event digest; other versions require their event digest")
        if self.expected_version + len(self.steps) > 2**53 - 1:
            raise ValueError("Plan exceeds the supported workflow version range")
        return self


PendingGuard = Literal["apply_previous_transition", "approve_candidate", "commit_fact_review"]


class CompiledReviewCommand(Contract):
    required_role: Literal["Knowledge.Ingest", "Fact.Approver"]
    pending_guards: list[PendingGuard]
    body: WorkflowTransition


class CompiledReviewPlan(Contract):
    plan_sha256: Sha256
    expected_version: int
    expected_event_sha256: Sha256 | None
    initial_stage: Stage
    method: Literal["POST"] = "POST"
    transition_path: str
    commands: list[CompiledReviewCommand]


def _completion_guards(pipe, scope, step, candidate):
    base = f"{scope_prefix(scope)}/runs/{step.run_id}"
    # The immutable review is published before the receipt. Read the later object first.
    receipt = read_optional(pipe.archive, base + "/commit.json")
    review = read_optional(pipe.archive, base + "/review.json")
    if receipt is not None:
        if _approval_digests(review, receipt, scope, step.run_id, step.candidate_sha256, len(candidate["facts"])) is None:
            raise HTTPException(409, "The candidate's existing review and commit receipt are inconsistent.")
        return []
    if candidate["errors"] or not candidate["facts"] or candidate["ontology_sha256"] != pipe.bundle.sha256:
        raise HTTPException(409, "The pinned candidate cannot be approved under the active release.")
    if review is None:
        return ["approve_candidate", "commit_fact_review"]
    if (not isinstance(review, dict) or review.get("tenant_id") != scope.tenant_id
            or not isinstance(review.get("review"), dict) or review["review"].get("decision") != "approve"
            or review["review"].get("candidate_sha256") != step.candidate_sha256):
        raise HTTPException(409, "An existing review prevents this candidate from being committed.")
    return ["commit_fact_review"]


def register_workflow_plan(app: FastAPI, runtime, principal) -> None:
    route = "/knowledge/{knowledge_base}/submissions/{submission_id}/workflow"

    @app.post(route + "/plans/compile", operation_id="compile_submission_review_plan", response_model=CompiledReviewPlan)
    def compile_plan(knowledge_base: str, submission_id: str, body: ReviewPlanRequest, p=Depends(principal)):
        """Compile 1–16 review steps into individual transition requests with explicit pending guards."""
        scope = scoped(p, knowledge_base, submission_id, "Knowledge.Read")
        for role in {TRANSITIONS[step.stage][1] for step in body.steps}:
            p.require(role, knowledge_base)
        pipe = runtime.pipeline
        prefix = scope_prefix(scope)
        tip = _latest(pipe.archive, prefix + "/workflow")
        if ((tip.version if tip else 0), (tip.event_sha256 if tip else None)) != (
                body.expected_version, body.expected_event_sha256):
            raise HTTPException(409, "The workflow tip has changed. Read its current version and event digest.")
        stage = initial = tip.stage if tip else "not_started"
        active_candidate = (tip.run_id, tip.candidate_sha256) if tip else None
        previous_command = tip.command_id if tip else None
        plan_sha = digest({"contract":"submission-review-plan/v1", "scope":scope.key,
                           "actor":p.subject_id, "plan":body.model_dump()})
        commands = []
        for index, step in enumerate(body.steps):
            allowed, role = TRANSITIONS[step.stage]
            if stage not in allowed:
                raise HTTPException(409, f"Step {index + 1} is unavailable from the preceding stage.")
            pin = (step.run_id, step.candidate_sha256)
            if step.stage != "in_review" and active_candidate != pin:
                raise HTTPException(409, f"Step {index + 1} must use the candidate currently under review.")
            record = read_optional(pipe.archive, f"{prefix}/runs/{step.run_id}/candidate.json")
            if record is None:
                raise HTTPException(404, "A scoped staged candidate was not found.")
            candidate = pipe._checked_candidate(scope, step.run_id, record)
            if candidate["candidate_sha256"] != step.candidate_sha256:
                raise HTTPException(409, f"The staged candidate digest differs at step {index + 1}.")
            pending = ["apply_previous_transition"] if index else []
            if step.stage == "review_complete":
                pending.extend(_completion_guards(pipe, scope, step, candidate))
            command = WorkflowTransition(
                **step.model_dump(), command_id=f"plan-{plan_sha}-{index + 1}",
                expected_version=body.expected_version + index, expected_previous_command_id=previous_command,
                expected_previous_event_sha256=body.expected_event_sha256 if index == 0 else None,
            )
            commands.append(CompiledReviewCommand(required_role=role, pending_guards=pending, body=command))
            stage, active_candidate, previous_command = step.stage, pin, command.command_id
        return CompiledReviewPlan(plan_sha256=plan_sha, expected_version=body.expected_version,
                                  expected_event_sha256=body.expected_event_sha256, initial_stage=initial,
                                  transition_path=f"/knowledge/{knowledge_base}/submissions/{submission_id}/workflow/transitions",
                                  commands=commands)
