"""Durable submission review stages in the scoped immutable artifact archive.

An ingester submits a staged candidate. A fact approver requests changes or records completion after the
candidate already has a fact-review and commit receipt. These markers leave canonical facts unchanged.
Reconciliation checks recorded scope, role, state and artifact references. An external revision/hash anchors
the expected tip. Without an anchor the checker reports only the contiguous prefix visible on this read.
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import AwareDatetime, Field, StringConstraints

from .archive import put_json
from .contracts import Contract, digest
from .pipeline import read_optional, scope_prefix, scoped
from .temporal import iso, utc

MAX_RECONCILIATION_EVENTS = 100


Stage = Literal["not_started", "in_review", "changes_requested", "review_complete"]
TargetStage = Literal["in_review", "changes_requested", "review_complete"]
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Version = Annotated[int, Field(ge=0, le=2**53 - 1)]
CommandId = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")]
Rationale = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1024)]
TRANSITIONS = {
    "in_review": ({"not_started", "changes_requested"}, "Knowledge.Ingest"),
    "changes_requested": ({"in_review"}, "Fact.Approver"),
    "review_complete": ({"in_review"}, "Fact.Approver"),
}


class WorkflowTransition(Contract):
    command_id: CommandId
    expected_version: Annotated[int, Field(strict=True, ge=0, lt=2**53 - 1)]
    stage: TargetStage
    run_id: Sha256
    candidate_sha256: Sha256
    rationale: Rationale
    # Omitted pins retain the stored bytes and command digests of existing clients.
    expected_previous_command_id: CommandId | None = Field(default=None, exclude_if=lambda value: value is None)
    expected_previous_event_sha256: Sha256 | None = Field(default=None, exclude_if=lambda value: value is None)


class WorkflowEvent(WorkflowTransition):
    version: Version
    previous_stage: Stage
    tenant_id: str
    knowledge_base: str
    submission_id: str
    actor: str
    required_role: Literal["Knowledge.Ingest", "Fact.Approver"]
    recorded_at: str
    ontology_sha256: Sha256
    previous_event_sha256: Sha256 | None
    event_sha256: Sha256
    commit_receipt_sha256: Sha256 | None
    fact_review_sha256: Sha256 | None


class WorkflowHistory(Contract):
    version: Version
    stage: Stage
    run_id: Sha256 | None
    candidate_sha256: Sha256 | None
    allowed_next_stages: list[TargetStage]
    history: list[WorkflowEvent]
    next_after_version: Version | None


class ReviewTiming(Contract):
    basis: Literal["caller_supplied_elapsed_hours"] = "caller_supplied_elapsed_hours"
    known_at: str
    review_hours: str
    outcome: Literal["no_review", "within_window", "due_now", "overdue", "closed_on_time", "closed_late"]
    stage_as_of: Stage
    version_as_of: Version
    run_id: Sha256 | None = None
    candidate_sha256: Sha256 | None = None
    started_at: str | None = None
    start_event_sha256: Sha256 | None = None
    due_at: str | None = None
    ended_at: str | None = None
    end_event_sha256: Sha256 | None = None


class WorkflowIssue(Contract):
    version: Version
    code: Literal["event_missing", "event_invalid", "event_digest", "scope", "version", "previous_event",
                  "stage_or_role", "candidate_changed", "candidate_provenance", "command_binding",
                  "approval_provenance", "tip_digest", "newer_revision"]


class WorkflowReconciliation(Contract):
    status: Literal["consistent", "discrepancies"]
    boundary: Literal["observed_prefix", "expected_revision", "expected_revision_and_hash"]
    version: Version
    checked_events: int
    issues: list[WorkflowIssue]


def _approval_digests(review, receipt, scope, run_id, candidate_sha256, fact_count):
    if (not isinstance(receipt, dict) or receipt.get("status") != "committed" or receipt.get("run_id") != run_id
            or type(receipt.get("fact_count")) is not int or receipt["fact_count"] != fact_count or fact_count < 1
            or not isinstance(receipt.get("version_ids"), list) or len(receipt["version_ids"]) < fact_count
            or not all(isinstance(item, str) and item for item in receipt["version_ids"])
            or not isinstance(review, dict) or review.get("tenant_id") != scope.tenant_id
            or not isinstance(review.get("reviewer"), str) or not review["reviewer"]
            or not isinstance(review.get("review"), dict)
            or review["review"].get("candidate_sha256") != candidate_sha256
            or review["review"].get("decision") != "approve"):
        return None
    return digest(review), digest(receipt)


def _checked_event(record, version):
    body = dict(record)
    checksum = body.pop("event_sha256")
    if digest(body) != checksum or body["version"] != version:
        raise RuntimeError("Workflow history failed integrity verification")
    return WorkflowEvent.model_validate(record)


def _read_event(archive, prefix, version):
    record = read_optional(archive, f"{prefix}/events/{version}.json")
    return _checked_event(record, version) if record is not None else None


def _latest(archive, prefix):
    # Only contiguous immutable revisions can publish. Find the current revision without listing every event.
    latest = _read_event(archive, prefix, 1)
    if latest is None:
        return None
    upper = 2
    while event := _read_event(archive, prefix, upper):
        latest = event
        upper *= 2
    while latest.version + 1 < upper:
        mid = (latest.version + upper) // 2
        event = _read_event(archive, prefix, mid)
        if event is None:
            upper = mid
        else:
            latest = event
    return latest


def _publish(archive, key, record):
    try:
        put_json(archive, key, record)
    except Exception:
        # Concurrent no-replace writes and lost acknowledgments resolve to the immutable winner.
        existing = read_optional(archive, key)
        if existing is None:
            raise HTTPException(503, "Workflow storage is unavailable. Retry the same command.") from None
        return existing
    return record


def _same_request(event, request, actor):
    return event.actor == actor and all(getattr(event, field) == getattr(request, field) for field in WorkflowTransition.model_fields)


def _matches_predecessor(body, previous):
    return ((body.expected_previous_command_id is None or (previous and body.expected_previous_command_id == previous.command_id))
            and (body.expected_previous_event_sha256 is None or (previous and body.expected_previous_event_sha256 == previous.event_sha256)))


def _transition(pipe, scope, actor, body):
    prefix = f"{scope_prefix(scope)}/workflow"
    archive = pipe.archive
    version = body.expected_version + 1
    winning_event = _read_event(archive, prefix, version)
    if winning_event is not None:
        if _same_request(winning_event, body, actor):
            return winning_event
        raise HTTPException(409, "This workflow version already has a different transition.")
    previous = _read_event(archive, prefix, body.expected_version) if body.expected_version else None
    if body.expected_version and previous is None:
        raise HTTPException(409, "The expected workflow version does not exist.")
    if not _matches_predecessor(body, previous):
        raise HTTPException(409, "The previous transition differs from the command's pinned predecessor.")
    previous_stage = previous.stage if previous else "not_started"
    allowed, role = TRANSITIONS[body.stage]
    if previous_stage not in allowed:
        raise HTTPException(409, "The requested transition is unavailable from the current review stage.")
    if body.stage != "in_review" and (body.run_id, body.candidate_sha256) != (previous.run_id, previous.candidate_sha256):
        raise HTTPException(409, "Use the candidate currently under workflow review.")

    base = f"{scope_prefix(scope)}/runs/{body.run_id}"
    archived = read_optional(archive, base + "/candidate.json")
    if archived is None:
        raise HTTPException(404, "The scoped staged candidate was not found.")
    candidate = pipe._checked_candidate(scope, body.run_id, archived)
    if candidate["candidate_sha256"] != body.candidate_sha256:
        raise HTTPException(409, "The staged candidate digest differs from the requested digest.")
    review_sha, receipt_sha = None, None
    if body.stage == "review_complete":
        receipt = read_optional(archive, base + "/commit.json")
        review = read_optional(archive, base + "/review.json")
        hashes = _approval_digests(review, receipt, scope, body.run_id, body.candidate_sha256, len(candidate["facts"]))
        if hashes is None:
            raise HTTPException(409, "The exact candidate needs a committed fact-review receipt.")
        review_sha, receipt_sha = hashes

    recorded_at = iso(pipe.clock())
    if previous and utc(recorded_at) < utc(previous.recorded_at):
        raise HTTPException(503, "Workflow clock precedes the previous transition. Retry the same command.")
    request = body.model_dump()
    binding = {"request_sha256": digest({"actor": actor, "request": request})}
    if _publish(archive, f"{prefix}/commands/{body.command_id}.json", binding) != binding:
        raise HTTPException(409, "The workflow command ID is bound to a different request.")
    event = {
        **request, "version": version, "previous_stage": previous_stage,
        "tenant_id": scope.tenant_id, "knowledge_base": scope.knowledge_base_id,
        "submission_id": scope.submission_id, "actor": actor, "required_role": role,
        "recorded_at": recorded_at, "ontology_sha256": candidate["ontology_sha256"],
        "previous_event_sha256": previous.event_sha256 if previous else None,
        "commit_receipt_sha256": receipt_sha, "fact_review_sha256": review_sha,
    }
    event["event_sha256"] = digest(event)
    winner = _checked_event(_publish(archive, f"{prefix}/events/{version}.json", event), version)
    if not _same_request(winner, body, actor):
        raise HTTPException(409, "Another transition won this workflow version.")
    return winner


def _audit_read(archive, key):
    try:
        return read_optional(archive, key)
    except (ValueError, UnicodeError):
        return False  # Present but malformed JSON, distinguishable from a missing object.
    except Exception:
        raise HTTPException(503, "Workflow reconciliation storage is unavailable.") from None


def _candidate_basis(pipe, scope, base, run_id):
    record = _audit_read(pipe.archive, base + "/candidate.json")
    if not isinstance(record, dict):
        return None
    try:
        checked = pipe._checked_candidate(scope, run_id, record)
        return checked["candidate_sha256"], checked["ontology_sha256"], len(checked["facts"])
    except (KeyError, TypeError, ValueError):
        return None


def _reconcile(pipe, scope, expected_version, expected_event_sha256):
    """Check archive provenance through the pinned revision, or up to the first absent revision.

    No listing permission is needed. An independently retained version/hash detects a lost or replaced tail.
    Authorization grants are evaluated for the caller now. Events record the role used when written.
    """
    if expected_version is not None and expected_version > MAX_RECONCILIATION_EVENTS:
        raise HTTPException(413, "Workflow reconciliation supports up to 100 transitions.")
    if expected_event_sha256 and not expected_version:
        raise HTTPException(422, "An expected event digest requires its positive workflow version.")
    archive = pipe.archive
    prefix = scope_prefix(scope) + "/workflow"
    boundary = "observed_prefix" if expected_version is None else "expected_revision"
    problems = []
    candidate_cache = {}
    command_ids = set()
    version, checked = 0, 0
    previous = None
    stop = MAX_RECONCILIATION_EVENTS + 1 if expected_version is None else expected_version
    for number in range(1, stop + 1):
        def issue(code):
            problems.append(WorkflowIssue(version=number, code=code))
        raw = _audit_read(archive, f"{prefix}/events/{number}.json")
        if raw is None and expected_version is None:
            break
        if number > MAX_RECONCILIATION_EVENTS:
            raise HTTPException(413, "Workflow reconciliation supports up to 100 transitions.")
        version = number
        if raw is None:
            issue("event_missing")
            previous = None
            continue
        checked += 1
        try:
            event = WorkflowEvent.model_validate(raw)
        except ValueError:
            issue("event_invalid")
            previous = None
            continue
        if digest({k: v for k, v in raw.items() if k != "event_sha256"}) != event.event_sha256:
            issue("event_digest")
        if (event.tenant_id, event.knowledge_base, event.submission_id) != (
                scope.tenant_id, scope.knowledge_base_id, scope.submission_id):
            issue("scope")
        if event.version != number or event.expected_version != number - 1:
            issue("version")
        if ((number > 1 and previous is None) or not _matches_predecessor(event, previous)
                or event.previous_event_sha256 != (previous.event_sha256 if previous else None)):
            issue("previous_event")
        prior = previous.stage if previous else "not_started"
        permitted, role = TRANSITIONS[event.stage]
        if event.previous_stage != prior or prior not in permitted or event.required_role != role:
            issue("stage_or_role")
        if event.stage != "in_review" and previous and (event.run_id, event.candidate_sha256) != (
                previous.run_id, previous.candidate_sha256):
            issue("candidate_changed")
        base = f"{scope_prefix(scope)}/runs/{event.run_id}"
        if event.run_id not in candidate_cache:
            candidate_cache[event.run_id] = _candidate_basis(pipe, scope, base, event.run_id)
        basis = candidate_cache[event.run_id]
        if basis is None or basis[:2] != (event.candidate_sha256, event.ontology_sha256):
            issue("candidate_provenance")
        binding = _audit_read(archive, f"{prefix}/commands/{event.command_id}.json")
        request = event.model_dump(include=set(WorkflowTransition.model_fields))
        if event.command_id in command_ids or binding != {"request_sha256": digest({"actor": event.actor, "request": request})}:
            issue("command_binding")
        command_ids.add(event.command_id)
        if event.stage == "review_complete":
            hashes = _approval_digests(_audit_read(archive, base + "/review.json"),
                                       _audit_read(archive, base + "/commit.json"), scope, event.run_id,
                                       event.candidate_sha256, basis[2] if basis is not None else 0)
            if hashes != (event.fact_review_sha256, event.commit_receipt_sha256):
                issue("approval_provenance")
        elif event.fact_review_sha256 or event.commit_receipt_sha256:
            issue("approval_provenance")
        previous = event

    if expected_version is not None and _audit_read(archive, f"{prefix}/events/{expected_version + 1}.json") is not None:
        problems.append(WorkflowIssue(version=expected_version + 1, code="newer_revision"))
    if expected_event_sha256:
        boundary = "expected_revision_and_hash"
        if previous is None or previous.event_sha256 != expected_event_sha256:
            problems.append(WorkflowIssue(version=expected_version, code="tip_digest"))
    return WorkflowReconciliation(status="discrepancies" if problems else "consistent", boundary=boundary,
                                  version=version, checked_events=checked, issues=problems)


def _assess_timing(archive, scope, review_hours, known_at):
    """Follow the verified prefix visible at the recorded cutoff. Re-entry starts a fresh elapsed-time cycle."""
    microseconds = review_hours * 3_600_000_000
    if microseconds != microseconds.to_integral_value():
        raise HTTPException(422, "The duration must resolve to a whole number of microseconds.")
    try:
        window = timedelta(microseconds=int(microseconds))
        cutoff = utc(known_at)
    except OverflowError:
        raise HTTPException(422, "The duration or cutoff exceeds the supported timestamp range.") from None
    hours = format(review_hours.normalize(), "f")
    prefix = scope_prefix(scope) + "/workflow"
    previous, start, stop = None, None, None
    for number in range(1, MAX_RECONCILIATION_EVENTS + 2):
        raw = _audit_read(archive, f"{prefix}/events/{number}.json")
        if raw is None:
            break
        try:
            event = _checked_event(raw, number)
            instant = utc(event.recorded_at)
        except (ValueError, TypeError, KeyError, RuntimeError):
            raise HTTPException(409, "The workflow history needs reconciliation.") from None
        if instant > cutoff:
            break
        if number > MAX_RECONCILIATION_EVENTS:
            raise HTTPException(413, "Review timing supports up to 100 visible transitions.")
        prior_stage = previous.stage if previous else "not_started"
        allowed, role = TRANSITIONS[event.stage]
        if ((event.tenant_id, event.knowledge_base, event.submission_id) != (
                scope.tenant_id, scope.knowledge_base_id, scope.submission_id)
                or event.expected_version != number - 1 or event.previous_stage != prior_stage
                or event.required_role != role or prior_stage not in allowed
                or event.previous_event_sha256 != (previous.event_sha256 if previous else None)
                or not _matches_predecessor(event, previous)
                or (previous and instant < utc(previous.recorded_at))):
            raise HTTPException(409, "The workflow history needs reconciliation.")
        if event.stage == "in_review":
            start, stop = event, None
        elif start and (event.run_id, event.candidate_sha256) == (start.run_id, start.candidate_sha256):
            stop = event
        else:
            raise HTTPException(409, "The workflow history needs reconciliation.")
        previous = event
    if not start:
        return ReviewTiming(known_at=iso(cutoff), review_hours=hours, outcome="no_review",
                            stage_as_of="not_started", version_as_of=0)
    try:
        due = utc(start.recorded_at) + window
    except OverflowError:
        raise HTTPException(422, "The supplied duration exceeds the supported timestamp range.") from None
    if stop:
        outcome = "closed_on_time" if utc(stop.recorded_at) <= due else "closed_late"
    elif cutoff < due:
        outcome = "within_window"
    elif cutoff == due:
        outcome = "due_now"
    else:
        outcome = "overdue"
    return ReviewTiming(known_at=iso(cutoff), review_hours=hours, outcome=outcome,
                        stage_as_of=previous.stage, version_as_of=previous.version, run_id=start.run_id,
                        candidate_sha256=start.candidate_sha256, started_at=start.recorded_at,
                        start_event_sha256=start.event_sha256, due_at=iso(due),
                        ended_at=stop.recorded_at if stop else None, end_event_sha256=stop.event_sha256 if stop else None)


def register_submission_workflow(app: FastAPI, runtime, principal) -> None:
    route = "/knowledge/{knowledge_base}/submissions/{submission_id}/workflow"

    @app.get(route, operation_id="get_submission_workflow", response_model=WorkflowHistory)
    def history(knowledge_base: str, submission_id: str, after_version: Annotated[Version, Query()] = 0,
                limit: Annotated[int, Query(ge=1, le=100)] = 25, p=Depends(principal)):
        """Read the current submission review stage and a page of transitions in ascending order."""
        scope = scoped(p, knowledge_base, submission_id, "Knowledge.Read")
        archive = runtime.pipeline.archive
        prefix = f"{scope_prefix(scope)}/workflow"
        last = _latest(archive, prefix)
        version = last.version if last else 0
        end = min(after_version + limit, version)
        events = []
        previous = _read_event(archive, prefix, after_version) if 0 < after_version < end else None
        for number in range(after_version + 1, end + 1):
            event = last if number == version else _read_event(archive, prefix, number)
            if (event is None or (number > 1 and previous is None)
                    or event.previous_event_sha256 != (previous.event_sha256 if previous else None)):
                raise RuntimeError("Workflow history has a missing or inconsistent revision")
            events.append(event)
            previous = event
        stage = last.stage if last else "not_started"
        allowed = [target for target, (stages, role) in TRANSITIONS.items() if stage in stages and role in p.roles]
        return WorkflowHistory(version=version, stage=stage, allowed_next_stages=allowed,
                               run_id=last.run_id if last else None, candidate_sha256=last.candidate_sha256 if last else None,
                               history=events, next_after_version=end if end < version else None)

    @app.get(route + "/review-timing", operation_id="assess_submission_review_timing", response_model=ReviewTiming)
    def assess_timing(knowledge_base: str, submission_id: str, review_hours: Annotated[Decimal, Query(gt=0, max_digits=20, decimal_places=10)],
                      known_at: AwareDatetime, p=Depends(principal)):
        """Compare elapsed UTC time for the latest visible review cycle with a caller-supplied window in hours."""
        scope = scoped(p, knowledge_base, submission_id, "Knowledge.Read")
        return _assess_timing(runtime.pipeline.archive, scope, review_hours, known_at)

    @app.get(route + "/reconciliation", operation_id="reconcile_submission_workflow", response_model=WorkflowReconciliation)
    def reconcile(knowledge_base: str, submission_id: str, expected_version: Annotated[Version | None, Query()] = None,
                  expected_event_sha256: Annotated[Sha256 | None, Query()] = None, p=Depends(principal)):
        """Check the observed workflow prefix or an independently pinned tip, up to 100 events. Returns issue codes only."""
        scope = scoped(p, knowledge_base, submission_id, "Knowledge.Read")
        return _reconcile(runtime.pipeline, scope, expected_version, expected_event_sha256)

    @app.post(route + "/transitions", operation_id="transition_submission_workflow", response_model=WorkflowEvent)
    def transition(knowledge_base: str, submission_id: str, body: WorkflowTransition, p=Depends(principal)):
        """Record a review stage for a specific candidate. Completion requires its existing fact-approval receipt."""
        scope = scoped(p, knowledge_base, submission_id, TRANSITIONS[body.stage][1])
        return _transition(runtime.pipeline, scope, p.subject_id, body)
