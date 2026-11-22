"""Complete local rehearsal using exactly one synthetic submission and its paired Fabric row."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from .auth import demo_principal
from .contracts import ChatRequest, FeedbackRequest, ReviewRecord
from .ontology import reconcile_ttl, release_bundle
from .runtime import create_runtime
from .archive import read_json
from .pipeline import scope_prefix
from .temporal import Scope


def run_demo(project: Path, output: Path) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    report_path = output / "demo-report.json"
    if report_path.exists():
        return json.loads(report_path.read_text())
    runtime = create_runtime(project, output)
    pipeline, principal = runtime.pipeline, demo_principal()
    sample = project / "examples/submission"
    scope = Scope(principal.tenant_id, "insurance", "submission-001")
    reconciliation = reconcile_ttl((sample / "corpus-ontology.ttl").read_text(), (sample / "fabric-ontology.ttl").read_text())
    (output / "ontology-reconciliation.json").write_text(json.dumps(reconciliation, indent=2))
    if not (output / "ontology-release").exists():
        release_bundle(pipeline.bundle, ReviewRecord(candidate_sha256=pipeline.bundle.sha256, decision="approve",
            rationale="Synthetic fixture approval for local learning; not production domain stewardship."),
            principal, "insurance", output / "ontology-release", reconciliation["conflicts"])
    pipeline.clock = lambda: "2026-11-01T00:00:00Z"
    candidate = pipeline.stage(principal, "insurance", "submission-001", "submission-001", (sample / "submission.md").read_bytes(), "text/markdown")
    commit = pipeline.approve(principal, "insurance", "submission-001", candidate["run_id"],
        ReviewRecord(candidate_sha256=candidate["candidate_sha256"], decision="approve",
                     rationale="Synthetic first-pass extraction approval for the single sample submission."))
    fabric = pipeline.attach_fabric(principal, "insurance", "submission-001", json.loads((sample / "fabric-snapshot.json").read_text()),
        json.loads((project / "ontology/baseline/fabric-bindings.json").read_text()))
    structured = pipeline.stage_fabric(principal, "insurance", "submission-001", json.loads((sample / "fabric-snapshot.json").read_text()),
        json.loads((project / "ontology/baseline/fabric-bindings.json").read_text()))
    pipeline.clock = lambda: "2026-11-02T00:00:00Z"
    pipeline.approve(principal, "insurance", "submission-001", structured["run_id"], ReviewRecord(
        candidate_sha256=structured["candidate_sha256"], decision="approve", rationale="Synthetic reviewer confirmed the exact policy key and corroborating Fabric values."))
    before_request = ChatRequest(knowledge_base="insurance", submission_id="submission-001", question="What is the each occurrence limit?",
        valid_at="2026-08-01T00:00:00Z", known_at="2026-11-10T00:00:00Z", fabric_snapshot_keys=[fabric["key"]],
        include_work_iq=True, include_fabric_iq=True, public_web_query="commercial general liability each occurrence limit definition")
    before = asyncio.run(runtime.chat.answer(principal, before_request))
    feedback = runtime.chat.feedback(principal, FeedbackRequest(knowledge_base="insurance", submission_id="submission-001",
        answer_id=before.answer_id, category="wrong_fact", comment="The attached E-01 endorsement increases the limit effective July 1.",
        proposed_value="3000000", command_id="single-submission-demo-feedback"))
    quote = "Endorsement E-01 increases the each occurrence limit to $3,000,000 USD effective 2026-07-01."
    correction = pipeline.stage_correction(principal, "insurance", "submission-001", candidate["run_id"],
        "eachOccurrenceLimit", "3000000", quote, "2026-07-01T00:00:00Z", feedback["feedback_id"])
    pipeline.clock = lambda: "2026-11-15T00:00:00Z"
    pipeline.approve(principal, "insurance", "submission-001", correction["run_id"], ReviewRecord(
        candidate_sha256=correction["candidate_sha256"], decision="approve", rationale="Synthetic reviewer verified the exact E-01 endorsement quote."))
    after = asyncio.run(runtime.chat.answer(principal, before_request.model_copy(update={"known_at": "2026-11-20T00:00:00Z"})))
    graph = pipeline.project(scope, "2026-08-01T00:00:00Z", "2026-11-20T00:00:00Z")
    resolution = read_json(pipeline.archive, f"{scope_prefix(scope)}/feedback/{feedback['feedback_id']}/resolution.json")
    def limit(known, valid):
        facts = pipeline.store.as_of(scope, valid_at=valid, known_at=known)
        return next(f.value["value"] for f in facts if f.slot.predicate.endswith("/EachOccurrenceLimit"))
    checks = {
        "past_knowledge_august_limit": limit("2026-11-10T00:00:00Z", "2026-08-01T00:00:00Z"),
        "current_knowledge_august_limit": limit("2026-11-20T00:00:00Z", "2026-08-01T00:00:00Z"),
        "current_knowledge_march_limit": limit("2026-11-20T00:00:00Z", "2026-03-01T00:00:00Z")}
    assert checks == {"past_knowledge_august_limit": "2000000", "current_knowledge_august_limit": "3000000", "current_knowledge_march_limit": "2000000"}
    # Only local synthetic answers are saved in the demo. Production chat persists hashes, not IQ excerpts.
    (output / "chat-before.json").write_text(before.model_dump_json(indent=2))
    (output / "chat-after.json").write_text(after.model_dump_json(indent=2))
    report = {"mode": "offline_single_submission", "submission_id": "submission-001", "sample_count": 1,
        "run_id": candidate["run_id"], "fabric_run_id": structured["run_id"], "correction_run_id": correction["run_id"], "fabric_snapshot_key": fabric["key"],
        "ontology_sha256": pipeline.bundle.sha256, "initial_fact_count": commit["fact_count"], "temporal_checks": checks,
        "feedback": {**feedback, "status": resolution["status"], "resolution_run_id": resolution["run_id"]}, "graph": graph, "source_status": [s.model_dump() for s in after.sources],
        "live_services_called": False}
    report_path.write_text(json.dumps(report, indent=2))
    pipeline.store.close()
    return report
