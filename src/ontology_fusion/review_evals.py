"""Exercise a single review from candidate disagreement through decision replay after a withdrawal."""
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from .api import create_app
from .api_evals import AFTER, AUGUST, BEFORE, PREDICATE, evaluation_directory
from .contracts import digest
from .demo import run_demo
from .evaluation import EvaluationResult
from .runtime import create_runtime


BASE = "/knowledge/insurance/submissions/submission-001"
CATALOG = "/knowledge/insurance/guidelines/gl-minimum-limit"
DECISIONS = BASE + "/decisions/gl-minimum-limit"
TIMES = {"valid_at": AUGUST, "known_at": AFTER}


def _pin(client, run):
    reply = client.get(BASE + "/reviews/" + run)
    reply.raise_for_status()
    return {key: reply.json()[key] for key in ("run_id", "candidate_sha256")}


def _post(client, path, body):
    reply = client.post(path, json=body)
    reply.raise_for_status()
    return reply.json()


def run_review_evals(project: Path) -> list[EvaluationResult]:
    results = []

    def score(name, passed, expected):
        results.append(EvaluationResult("review-" + name, "governed-review", bool(passed), expected))

    with evaluation_directory(project) as destination:
        seed = run_demo(project, destination)
        rt = create_runtime(project, destination)
        with closing(rt.pipeline.store), TestClient(create_app(rt)) as client:
            original = _pin(client, seed["run_id"])
            correction = _pin(client, seed["correction_run_id"])
            package = _post(client, BASE + "/package/check", {"checklist": [
                {"document_id": "submission-001", "receipt": original}, {"document_id": "additional-form"}]})
            score("incomplete-package", package["outcome"] == "listed_sources_unverified"
                  and [x["status"] for x in package["items"]] == ["verified", "no_receipt"],
                  "Verify the original bytes and leave the additional form unverified.")

            comparison = _post(client, BASE + "/claim-comparisons", {"left": original, "right": correction,
                                                                      "valid_at": AUGUST})
            differences = [p for p in comparison["claims"] if p["state"] == "different_values"]
            score("competing-limits", len(differences) == 1 and differences[0]["slot"]["predicate"] == PREDICATE
                  and differences[0]["left"]["value"]["value"] == "2000000"
                  and differences[0]["right"]["value"]["value"] == "3000000",
                  "Identify the two cited limits as competing claims for the same effective slot.")

            rt.pipeline.clock = lambda: BEFORE
            plan_request = {"expected_version": 0, "expected_event_sha256": None, "steps": [
                {**original, "stage": stage, "rationale": "Check the original public review fixture."}
                for stage in ("in_review", "review_complete")]}
            plan = _post(client, BASE + "/workflow/plans/compile", plan_request)
            first, last = plan["commands"]
            score("plan", plan["initial_stage"] == "not_started" and first["body"]["expected_version"] == 0
                  and last["body"]["expected_version"] == 1
                  and first["body"]["command_id"] == last["body"]["expected_previous_command_id"]
                  and client.get(BASE + "/workflow").json()["version"] == 0,
                  "Compilation pins the next stages to each other without advancing the workflow.")
            _post(client, BASE + "/workflow/transitions", first["body"])
            tip = _post(client, BASE + "/workflow/transitions", last["body"])
            checked = client.get(BASE + "/workflow/reconciliation", params={
                "expected_version": 2, "expected_event_sha256": tip["event_sha256"]})
            checked.raise_for_status()
            score("review-chain", checked.json()["status"] == "consistent" and checked.json()["checked_events"] == 2
                  and tip["stage"] == "review_complete" and bool(tip["commit_receipt_sha256"]),
                  "The retained workflow tip verifies both transitions and the separate fact approval.")
            timing = client.get(BASE + "/workflow/review-timing", params={"review_hours": "1.5", "known_at": AFTER})
            timing.raise_for_status()
            score("elapsed-window", timing.json()["outcome"] == "closed_on_time"
                  and timing.json()["basis"] == "caller_supplied_elapsed_hours",
                  "The review closed within the caller-selected 1.5-hour window.")
            definition = {"minimum_usd": "2500000", "policy_version": "1", "policy_reference": "evaluation-only",
                          "valid_from": "2026-01-01T00:00:00Z", "valid_to": "2027-01-01T00:00:00Z"}
            draft = _post(client, CATALOG + "/preview", definition)
            guideline = _post(client, CATALOG + "/releases", {"definition": definition,
                              "expected_definition_sha256": draft["definition_sha256"],
                              "rationale": "The synthetic fixture specifies this threshold."})
            release = guideline["guideline_sha256"]
            assess = BASE + "/assessments/gl-guidelines/" + release
            score("pre-publication", client.post(assess, json={**TIMES, "known_at": "2026-11-09T00:00:00Z"}).status_code == 409,
                  "A threshold cannot govern a query predating its approval.")
            assessment = _post(client, assess, TIMES)
            score("approved-rule", assessment["outcome"] == "meets_minimum" and assessment["observed_usd"] == "3000000.00"
                  and assessment["rule"]["guideline_sha256"] == release,
                  "The pinned steward-approved USD 2.5M rule passes on the endorsed USD 3M limit.")
            scenario = _post(client, BASE + "/scenarios/gl-guidelines/" + release,
                             {**TIMES, "assumed_each_occurrence_usd": "2000000"})
            score("hypothetical", scenario["kind"] == "hypothetical"
                  and scenario["baseline"]["observed_usd"] == "3000000.00"
                  and scenario["hypothetical"]["outcome"] == "below_minimum"
                  and scenario["hypothetical"]["change_from_baseline_usd"] == "-1000000.00",
                  "A hypothetical $1M decrease leaves the approved $3M baseline intact.")
            root = next(f["slot"]["subject"] for f in assessment["inputs"] if f["slot"]["predicate"].endswith("/PolicyNumber"))
            fact = next(f for f in assessment["inputs"] if f["slot"]["predicate"] == PREDICATE)
            search = {"query": "each occurrence limit", "limit": 1, "root_subject": root, **TIMES}
            hit = _post(client, BASE + "/evidence/search", search)["hits"]
            score("ranked-path", len(hit) == 1 and hit[0]["fact"]["version_id"] == fact["version_id"]
                  and hit[0]["via_relationship"]["slot"]["subject"] == root
                  and hit[0]["via_relationship"]["slot"]["object_entity"] == fact["slot"]["subject"],
                  "The first hit is the approved limit with its connecting policy-to-coverage edge.")

            rt.pipeline.clock = lambda: "2026-11-21T00:00:00Z"
            command = {**TIMES, "minimum_usd": definition["minimum_usd"], "guideline_sha256": release,
                       "expected_rule_sha256": assessment["rule_sha256"], "expected_basis_sha256": assessment["basis_sha256"],
                       "rationale": "The reviewer confirmed the fixture policy and its dated evidence."}
            recorded = _post(client, DECISIONS, command)
            score("decision-retry", recorded == _post(client, DECISIONS, command)
                  and recorded["decision_sha256"] == digest(recorded["decision"]),
                  "Repeating exact reviewer approval returns the same content-addressed decision.")

            target = _post(client, BASE + "/retractions", {"version_id": fact["version_id"],
                           "reason": "The fixture reviewer withdrew the disputed endorsed limit."})
            pin = target["proposal_sha256"]
            reviewed = _post(client, f"{BASE}/retractions/{pin}/review", {"candidate_sha256": pin, "decision": "approve",
                             "rationale": "The supplied target matches the disputed record."})
            later = _post(client, assess, {**TIMES, "known_at": "2026-11-22T00:00:00Z"})
            score("withdrawal", reviewed["status"] == "retracted" and later["outcome"] == "abstained"
                  and later["observed_usd"] is None, "A withdrawn approved limit cannot support a later assessment.")
            replay = _post(client, f"{DECISIONS}/{recorded['decision_sha256']}/replay", None)
            score("historical-decision", replay["state"] == "verified" and replay["receipt"] == recorded
                  and replay["receipt"]["decision"]["assessment"] == assessment,
                  "The earlier decision reproduces exactly after the underlying limit is withdrawn.")
    return results
