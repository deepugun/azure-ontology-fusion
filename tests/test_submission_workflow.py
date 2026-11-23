from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock

from fastapi.testclient import TestClient
import pytest

from ontology_fusion.api import create_app
from ontology_fusion.api_assurance import _FixtureVerifier
from ontology_fusion.contracts import digest
from ontology_fusion.runtime import create_runtime
from ontology_fusion.temporal import Scope

ROOT = Path(__file__).resolve().parents[1]
BASE = "/knowledge/insurance/submissions/submission-001"
ROUTE = BASE + "/workflow"
SCOPE = Scope("fixture-a", "insurance", "submission-001")


def headers(actor):
    return {"Authorization": f"Bearer {actor}"}


@pytest.fixture
def fixture(tmp_path):
    rt = create_runtime(ROOT, tmp_path)
    rt.local = False
    rt.release_knowledge_base = "insurance"
    with TestClient(create_app(rt, _FixtureVerifier()), raise_server_exceptions=False) as client:
        uploaded = client.put(BASE + "/documents/synthetic", content=(ROOT / "examples/submission/submission.md").read_bytes(),
                              headers={**headers("ingester"), "Content-Type": "text/markdown"})
        assert uploaded.status_code == 202, uploaded.text
        candidate = uploaded.json()
        yield client, rt.pipeline, {k: candidate[k] for k in ("run_id", "candidate_sha256")}
    rt.pipeline.store.close()


def command(candidate, stage="in_review", version=0, command_id="enter", rationale="Check the staged evidence."):
    return {**candidate, "expected_version": version, "command_id": command_id, "stage": stage, "rationale": rationale}


def send(client, body, actor="ingester", route=ROUTE):
    return client.post(route + "/transitions", json=body, headers=headers(actor))


def test_stages_history_and_receipt_binding(fixture):
    client, pipe, candidate = fixture
    first_read = client.get(ROUTE, headers=headers("reader"))
    assert first_read.status_code == 200, first_read.text
    assert first_read.json()["stage"] == "not_started" and first_read.json()["version"] == 0
    first = command(candidate)
    entered = send(client, first)
    assert entered.status_code == 200, entered.text
    assert send(client, first).json() == entered.json()
    request_changes = send(client, command(candidate, "changes_requested", 1, "revise"), "reviewer")
    assert request_changes.status_code == 200, request_changes.text
    assert send(client, command(candidate, version=2)).status_code == 409  # Already bound at version zero.
    assert send(client, command(candidate, version=2, command_id="resubmit")).status_code == 200
    completion = command(candidate, "review_complete", 3, "finish")
    assert send(client, completion, "reviewer").status_code == 409
    assert pipe.store.history(SCOPE) == []
    approval = client.post(BASE + "/reviews/" + candidate["run_id"], headers=headers("reviewer"),
                           json={"candidate_sha256": candidate["candidate_sha256"],
                                 "decision": "approve", "rationale": "Confirmed this synthetic candidate."})
    assert approval.status_code == 200, approval.text
    approved = pipe.store.history(SCOPE)
    complete = send(client, completion, "reviewer")
    assert complete.status_code == 200, complete.text
    assert complete.json()["commit_receipt_sha256"] == digest(approval.json())
    assert send(client, first).json() == entered.json()  # Old commands replay even after later transitions.
    assert send(client, command(candidate, version=4, command_id="fifth")).status_code == 409
    assert pipe.store.history(SCOPE) == approved
    first_page = client.get(ROUTE, params={"limit": 2}, headers=headers("reader")).json()
    second_page = client.get(ROUTE, params={"limit": 2, "after_version": first_page["next_after_version"]},
                             headers=headers("reader")).json()
    assert first_page["stage"] == "review_complete" and first_page["version"] == 4
    assert second_page["next_after_version"] is None
    last_hash = None
    for index, event in enumerate(first_page["history"] + second_page["history"], start=1):
        assert event["version"] == index and event["previous_event_sha256"] == last_hash
        last_hash = event.pop("event_sha256")
        assert digest(event) == last_hash
        assert event["actor"] == ("ingester" if event["stage"] == "in_review" else "reviewer")
        assert (event["tenant_id"], event["knowledge_base"], event["submission_id"]) == (
            SCOPE.tenant_id, SCOPE.knowledge_base_id, SCOPE.submission_id)


def test_authorization_scope_conflicts_and_input_validation(fixture, monkeypatch):
    client, pipe, candidate = fixture
    body = command(candidate)
    read = Mock(wraps=pipe.archive.read)
    monkeypatch.setattr(pipe.archive, "read", read)
    assert client.get(ROUTE).status_code == 401
    assert client.get(ROUTE, headers=headers("ingester")).status_code == 403
    assert send(client, body, "reader").status_code == 403
    assert send(client, body, "reviewer").status_code == 403
    assert send(client, command(candidate, "review_complete", 0), "ingester").status_code == 403
    assert send(client, body, route=ROUTE.replace("/insurance/", "/another/")).status_code == 403
    read.assert_not_called()
    assert send(client, body, route=ROUTE.replace("submission-001", "submission-002")).status_code == 404
    assert send(client, {**body, "candidate_sha256": "0" * 64}).status_code == 409
    assert send(client, {**body, "command_id": "../x"}).status_code == 422
    assert send(client, {**body, "expected_version": True}).status_code == 422
    assert send(client, {**body, "stage": "policy_issued"}).status_code == 422
    assert send(client, {**body, "actor": "other"}).status_code == 422
    assert send(client, {**body, "expected_version": 100}).status_code == 409
    assert send(client, body).status_code == 200
    assert send(client, {**body, "rationale": "Different command content."}).status_code == 409
    assert send(client, command({**candidate, "run_id": "a"*64}, "changes_requested", 1, "revise"),
                "reviewer").status_code == 409
    assert client.get(ROUTE, headers=headers("other-tenant-reader")).json()["history"] == []


@pytest.mark.parametrize("identical", [False, True])
def test_concurrent_publish_has_one_revision(fixture, monkeypatch, identical):
    client, pipe, candidate = fixture
    original = pipe.archive.put_immutable
    ready = Barrier(2)
    def before_publish(key, data, content_type):
        if key.endswith("/workflow/events/1.json"):
            ready.wait(timeout=10)
        return original(key, data, content_type)
    monkeypatch.setattr(pipe.archive, "put_immutable", before_publish)
    with ThreadPoolExecutor(max_workers=2) as workers:
        requests = [command(candidate, command_id=cmd) for cmd in (("enter", "enter") if identical else ("a", "b"))]
        responses = list(workers.map(lambda body: send(client, body), requests))
    assert sorted(response.status_code for response in responses) == ([200, 200] if identical else [200, 409])
    if identical:
        assert responses[0].json() == responses[1].json()
    assert len(client.get(ROUTE, headers=headers("reader")).json()["history"]) == 1
    assert pipe.store.history(SCOPE) == []


def test_retry_after_partial_write_and_lost_ack(fixture, monkeypatch):
    client, pipe, candidate = fixture
    original = pipe.archive.put_immutable
    body = command(candidate)
    def fail_before_event(key, data, content_type):
        if key.endswith("/workflow/events/1.json"):
            raise OSError("Temporary storage failure")
        return original(key, data, content_type)
    monkeypatch.setattr(pipe.archive, "put_immutable", fail_before_event)
    assert send(client, body).status_code == 503
    assert client.get(ROUTE, headers=headers("reader")).json()["version"] == 0
    assert send(client, {**body, "rationale": "Different content on a reserved command."}).status_code == 409
    def commit_then_timeout(key, data, content_type):
        original(key, data, content_type)
        raise TimeoutError("Lost storage acknowledgment")
    monkeypatch.setattr(pipe.archive, "put_immutable", commit_then_timeout)
    recovered = send(client, body)
    assert recovered.status_code == 200, recovered.text
    assert send(client, body).json() == recovered.json()
    assert len(client.get(ROUTE, headers=headers("reader")).json()["history"]) == 1


def test_paged_history_checks_its_predecessor_link(fixture, monkeypatch):
    import json
    client, pipe, candidate = fixture
    assert send(client, command(candidate)).status_code == 200
    assert send(client, command(candidate, "changes_requested", 1, "revise"), "reviewer").status_code == 200
    read = pipe.archive.read

    def broken_link(key):
        raw = read(key)
        if key.endswith("/workflow/events/2.json"):
            event = json.loads(raw)
            event.pop("event_sha256")
            event["previous_event_sha256"] = "0" * 64
            event["event_sha256"] = digest(event)
            return json.dumps(event).encode()
        return raw

    monkeypatch.setattr(pipe.archive, "read", broken_link)
    response = client.get(ROUTE, params={"after_version": 1}, headers=headers("reader"))
    assert response.status_code == 500
    assert candidate["run_id"] not in response.text


def finish_review(client, candidate):
    assert send(client, command(candidate)).status_code == 200
    receipt = client.post(BASE + "/reviews/" + candidate["run_id"], headers=headers("reviewer"),
                          json={"candidate_sha256": candidate["candidate_sha256"], "decision": "approve",
                                "rationale": "Reviewed the synthetic evidence."})
    assert receipt.status_code == 200
    return send(client, command(candidate, "review_complete", 1, "finish"), "reviewer").json()


def test_reconciliation_is_read_only_checks_review_and_commit_and_never_echoes_artifacts(fixture, monkeypatch):
    import json
    client, pipe, candidate = fixture
    completed = finish_review(client, candidate)
    assert completed["fact_review_sha256"] and completed["commit_receipt_sha256"]
    route = ROUTE + "/reconciliation"
    anchor = {"expected_version": 2, "expected_event_sha256": completed["event_sha256"]}
    never_write = Mock(side_effect=AssertionError("Reconciliation must never publish"))
    monkeypatch.setattr(pipe.archive, "put_immutable", never_write)
    assert client.get(route, params=anchor, headers=headers("reader")).json() == {
        "status": "consistent", "boundary": "expected_revision_and_hash", "version": 2,
        "checked_events": 2, "issues": []}
    assert client.get(route, headers=headers("reader")).json()["boundary"] == "observed_prefix"
    assert client.get(route, params={"expected_version": 1}, headers=headers("reader")).json()["issues"] == [
        {"version": 2, "code": "newer_revision"}]
    read = pipe.archive.read
    for damaged, expected in (("/commit.json", "approval_provenance"), ("/review.json", "approval_provenance"),
                              ("/candidate.json", "candidate_provenance"), ("/commands/finish.json", "command_binding")):
        def damaged_read(key):
            raw = read(key)
            if key.endswith(damaged):
                item = json.loads(raw)
                item["untracked_change"] = "nonpublic fixture marker"
                return json.dumps(item).encode()
            return raw
        monkeypatch.setattr(pipe.archive, "read", damaged_read)
        response = client.get(route, params=anchor, headers=headers("reader"))
        assert response.status_code == 200, response.text
        assert {"version": 2, "code": expected} in response.json()["issues"]
        assert "nonpublic fixture marker" not in response.text and candidate["run_id"] not in response.text
    never_write.assert_not_called()


def test_reconciliation_verifies_pinned_gap_chain_scope_roles_and_expected_version(fixture, monkeypatch):
    import json
    client, pipe, candidate = fixture
    completed = finish_review(client, candidate)
    route = ROUTE + "/reconciliation"
    anchor = {"expected_version": 2, "expected_event_sha256": completed["event_sha256"]}
    read = pipe.archive.read
    def altered(key):
        raw = read(key)
        if key.endswith("/events/1.json"):
            raise FileNotFoundError
        if key.endswith("/events/2.json"):
            event = json.loads(raw)
            event.update(tenant_id="different-scope", required_role="Knowledge.Ingest", expected_version=9,
                         event_sha256="0"*64)
            return json.dumps(event).encode()
        return raw
    monkeypatch.setattr(pipe.archive, "read", altered)
    assert client.get(route, headers=headers("reader")).json()["version"] == 0
    result = client.get(route, params=anchor, headers=headers("reader")).json()
    assert result["status"] == "discrepancies" and result["checked_events"] == 1
    codes = {issue["code"] for issue in result["issues"]}
    assert codes >= {"event_missing", "event_digest", "scope", "stage_or_role", "version",
                     "previous_event", "command_binding", "tip_digest"}
    assert "different-scope" not in str(result)


def test_reconciliation_bounds_and_role_filtered_next_steps(fixture, monkeypatch):
    client, pipe, candidate = fixture
    old = _FixtureVerifier.verify
    def with_combined_roles(self, token):
        if token == "operator":
            return old(self, "reader").model_copy(update={"roles": frozenset({"Knowledge.Read", "Knowledge.Ingest", "Fact.Approver"})})
        return old(self, token)
    monkeypatch.setattr(_FixtureVerifier, "verify", with_combined_roles)
    assert client.get(ROUTE, headers=headers("reader")).json()["allowed_next_stages"] == []
    assert client.get(ROUTE, headers=headers("operator")).json()["allowed_next_stages"] == ["in_review"]
    assert send(client, command(candidate)).status_code == 200
    assert set(client.get(ROUTE, headers=headers("operator")).json()["allowed_next_stages"]) == {"changes_requested", "review_complete"}
    route = ROUTE + "/reconciliation"
    assert client.get(route, headers=headers("ingester")).status_code == 403
    assert client.get(route, params={"expected_event_sha256": "0"*64}, headers=headers("reader")).status_code == 422
    assert client.get(route, params={"expected_version":101}, headers=headers("reader")).status_code == 413
    monkeypatch.setattr(pipe.archive, "read", lambda _: b'{}')
    assert client.get(route, headers=headers("reader")).status_code == 413


def test_review_timing_at_open_closed_and_resubmitted_boundaries(fixture, monkeypatch):
    client, pipe, candidate = fixture
    route = ROUTE + "/review-timing"
    clock = ["2026-11-20T09:00:00Z"]
    monkeypatch.setattr(pipe, "clock", lambda: clock[0])
    def timing(at, hours=2):
        response = client.get(route, params={"known_at": at, "review_hours": hours}, headers=headers("reader"))
        assert response.status_code == 200, response.text
        return response.json()
    empty = timing("2026-11-20T08:59:59.999999Z")
    assert empty["outcome"] == "no_review" and empty["stage_as_of"] == "not_started"
    assert empty["started_at"] is empty["due_at"] is empty["ended_at"] is empty["run_id"] is None
    entered = send(client, command(candidate)).json()
    before_due = timing("2026-11-20T12:59:59.999999+02:00")
    assert before_due["outcome"] == "within_window" and before_due["version_as_of"] == 1
    assert before_due["start_event_sha256"] == entered["event_sha256"] and before_due["end_event_sha256"] is None
    assert before_due["started_at"] == entered["recorded_at"] and before_due["due_at"] == "2026-11-20T11:00:00.000000Z"
    fractional = timing("2026-11-20T10:30:00Z", "1.500")
    assert fractional["outcome"] == "due_now" and fractional["review_hours"] == "1.5"
    assert fractional["due_at"] == "2026-11-20T10:30:00.000000Z"
    assert timing("2026-11-20T11:00:00Z")["outcome"] == "due_now"
    assert timing("2026-11-20T11:00:00.000001Z")["outcome"] == "overdue"
    clock[0] = "2026-11-20T11:00:00Z"
    stopped = send(client, command(candidate, "changes_requested", 1, "revise"), "reviewer").json()
    closed = timing(clock[0])
    assert (closed["stage_as_of"], closed["outcome"], closed["end_event_sha256"]) == (
        "changes_requested", "closed_on_time", stopped["event_sha256"])
    clock[0] = "2026-11-21T10:00:00Z"
    restarted = send(client, command(candidate, version=2, command_id="restart")).json()
    assert timing(clock[0])["start_event_sha256"] == restarted["event_sha256"]
    assert timing(clock[0])["due_at"] == "2026-11-21T12:00:00.000000Z"
    clock[0] = "2026-11-21T12:00:00.000001Z"
    approval = client.post(BASE + "/reviews/" + candidate["run_id"], headers=headers("reviewer"),
                           json={"candidate_sha256": candidate["candidate_sha256"], "decision": "approve",
                                 "rationale": "Reviewed the synthetic evidence."})
    assert approval.status_code == 200, approval.text
    completed = send(client, command(candidate, "review_complete", 3, "finish"), "reviewer").json()
    before = pipe.store.history(SCOPE)
    writes = Mock(side_effect=AssertionError("Timing assessment must be read-only"))
    monkeypatch.setattr(pipe.archive, "put_immutable", writes)
    assert timing("2026-11-20T12:59:59.999999+02:00") == before_due
    assert timing("2026-11-20T08:59:59.999999Z") == empty
    for hours, outcome in [(1, "closed_late"), (2, "closed_late"), (3, "closed_on_time")]:
        assessed = timing("2026-11-23T00:00:00Z", hours)
        assert (assessed["version_as_of"], assessed["stage_as_of"], assessed["outcome"]) == (4, "review_complete", outcome)
        assert assessed["ended_at"] == completed["recorded_at"] and assessed["end_event_sha256"] == completed["event_sha256"]
        assert assessed["basis"] == "caller_supplied_elapsed_hours" and assessed["review_hours"] == str(hours)
    assert pipe.store.history(SCOPE) == before
    writes.assert_not_called()


def test_review_timing_scope_input_walk_bounds_and_clock_order(fixture, monkeypatch):
    client, pipe, candidate = fixture
    route = ROUTE + "/review-timing"
    params = {"known_at": "2026-11-21T00:00:00Z", "review_hours": 24}
    read = Mock(wraps=pipe.archive.read)
    monkeypatch.setattr(pipe.archive, "read", read)
    assert client.get(route, params=params).status_code == 401
    assert client.get(route, params=params, headers=headers("reviewer")).status_code == 403
    assert client.get(route.replace("/insurance/", "/other/"), params=params, headers=headers("reader")).status_code == 403
    read.assert_not_called()
    for invalid in [{"known_at": params["known_at"]}, {"review_hours": 2}, {**params, "known_at": "2026-11-21"},
                    {**params, "review_hours": 0}, {**params, "review_hours": "0.000000001"}]:
        assert client.get(route, params=invalid, headers=headers("reader")).status_code == 422
    clock = ["2026-11-20T09:00:00Z"]
    monkeypatch.setattr(pipe, "clock", lambda: clock[0])
    assert send(client, command(candidate)).status_code == 200
    assert client.get(route, params=params, headers=headers("other-tenant-reader")).json()["run_id"] is None
    assert client.get(route.replace("submission-001", "different"), params=params, headers=headers("reader")).json()["outcome"] == "no_review"
    clock[0] = "2026-11-20T08:00:00Z"
    changes = command(candidate, "changes_requested", 1, "revise")
    assert send(client, changes, "reviewer").status_code == 503
    clock[0] = "2026-11-21T00:00:00Z"
    assert send(client, changes, "reviewer").status_code == 200
    assert client.get(route, params={**params, "review_hours":10**12}, headers=headers("reader")).status_code == 422
    monkeypatch.setattr("ontology_fusion.submission_workflow.MAX_RECONCILIATION_EVENTS", 1)
    assert client.get(route, params=params, headers=headers("reader")).status_code == 413
    earlier = client.get(route, params={**params, "known_at":"2026-11-20T10:00:00Z"}, headers=headers("reader"))
    assert earlier.status_code == 200 and earlier.json()["ended_at"] is None


@pytest.fixture
def plan_api(fixture, monkeypatch):
    old = _FixtureVerifier.verify
    def verify(self, token):
        if token == "planner":
            return old(self, "reader").model_copy(update={"subject_id": "planner",
                "roles": frozenset({"Knowledge.Read", "Knowledge.Ingest", "Fact.Approver"})})
        return old(self, token)
    monkeypatch.setattr(_FixtureVerifier, "verify", verify)
    return fixture


def plan_body(candidate, stages, tip=None):
    return {"expected_version": tip["version"] if tip else 0,
            "expected_event_sha256": tip["event_sha256"] if tip else None,
            "steps": [{"stage": stage, **candidate, "rationale": "Check this synthetic review candidate."}
                      for stage in stages]}


def compile_plan(client, instruction, actor="planner"):
    return client.post(ROUTE + "/plans/compile", json=instruction, headers=headers(actor))


def test_compiled_plan_is_read_only_and_commands_keep_normal_guard_and_replay_behavior(plan_api, monkeypatch):
    client, pipe, candidate = plan_api
    instruction = plan_body(candidate, ["in_review", "review_complete"])
    with monkeypatch.context() as patch:
        writes = Mock(side_effect=AssertionError("Compilation must not publish"))
        patch.setattr(pipe.archive, "put_immutable", writes)
        response = compile_plan(client, instruction)
        assert response.status_code == 200, response.text
        plan = response.json()
        assert compile_plan(client, instruction).json() == plan
        writes.assert_not_called()
    assert pipe.store.history(SCOPE) == [] and client.get(ROUTE, headers=headers("reader")).json()["version"] == 0
    assert plan["method"] == "POST" and plan["transition_path"] == ROUTE + "/transitions"
    first, second = plan["commands"]
    assert [first["body"]["expected_version"], second["body"]["expected_version"]] == [0, 1]
    assert first["pending_guards"] == [] and first["required_role"] == "Knowledge.Ingest"
    assert second["required_role"] == "Fact.Approver" and second["pending_guards"] == [
        "apply_previous_transition", "approve_candidate", "commit_fact_review"]
    assert second["body"]["expected_previous_command_id"] == first["body"]["command_id"]
    assert send(client, second["body"], "planner").status_code == 409
    entered = send(client, first["body"], "planner").json()
    assert send(client, first["body"], "planner").json() == entered
    assert compile_plan(client, instruction).status_code == 409
    assert send(client, second["body"], "planner").status_code == 409
    review = {"candidate_sha256": candidate["candidate_sha256"], "decision": "approve",
              "rationale": "Reviewed these synthetic source spans."}
    review_path = BASE + "/reviews/" + candidate["run_id"]
    remaining = plan_body(candidate, ["review_complete"], entered)
    with monkeypatch.context() as patch:
        patch.setattr(pipe.store, "commit_many", Mock(side_effect=OSError("temporary database failure")))
        assert client.post(review_path, headers=headers("reviewer"), json=review).status_code == 500
    assert compile_plan(client, remaining).json()["commands"][0]["pending_guards"] == ["commit_fact_review"]
    assert client.post(review_path, headers=headers("reviewer"), json=review).status_code == 200
    assert compile_plan(client, remaining).json()["commands"][0]["pending_guards"] == []
    finished = send(client, second["body"], "planner")
    assert finished.status_code == 200 and finished.json()["stage"] == "review_complete"
    assert send(client, second["body"], "planner").json() == finished.json()
    assert client.get(ROUTE + "/reconciliation", headers=headers("reader")).json()["status"] == "consistent"


def test_compiled_next_command_is_bound_to_the_actual_preceding_command(plan_api):
    client, _, candidate = plan_api
    instruction = plan_body(candidate, ["in_review", "changes_requested"])
    commands = compile_plan(client, instruction).json()["commands"]
    competing = send(client, command(candidate, command_id="manual-first"), "ingester").json()
    assert send(client, commands[1]["body"], "planner").status_code == 409
    assert client.get(ROUTE, headers=headers("reader")).json()["version"] == 1
    follow = plan_body(candidate, ["changes_requested"], competing)
    assert compile_plan(client, {**follow, "expected_event_sha256": "0"*64}).status_code == 409
    body = compile_plan(client, follow).json()["commands"][0]["body"]
    assert body["expected_previous_event_sha256"] == competing["event_sha256"]
    assert body["expected_previous_command_id"] == "manual-first"
    assert send(client, {**body, "expected_previous_event_sha256": "0"*64}, "planner").status_code == 409
    assert send(client, body, "planner").status_code == 200
    unpinned = {k: v for k, v in body.items() if not k.startswith("expected_previous_")}
    assert send(client, unpinned, "planner").status_code == 409


def test_plan_rejects_unsupported_inputs_and_requires_all_roles_and_real_candidates(plan_api, monkeypatch):
    client, pipe, candidate = plan_api
    instruction = plan_body(candidate, ["in_review", "review_complete"])
    read = Mock(wraps=pipe.archive.read)
    monkeypatch.setattr(pipe.archive, "read", read)
    for actor in ("reader", "reviewer", "ingester"):
        assert compile_plan(client, instruction, actor).status_code == 403
    assert client.post(ROUTE.replace("/insurance/", "/another/") + "/plans/compile",
                       json=instruction, headers=headers("planner")).status_code == 403
    read.assert_not_called()
    first = instruction["steps"][0]
    for invalid in [{**instruction, "expected_version": True}, {**instruction, "expected_event_sha256": "0"*64},
                    {**instruction, "steps":[]}, {**instruction, "steps":[first]*17},
                    {**instruction, "steps":[{**first, "stage":"issue_policy"}]},
                    {**instruction, "steps":[{**first, "when":"True"}]}, {**instruction, "auto_execute":True}]:
        assert compile_plan(client, invalid).status_code == 422
    assert compile_plan(client, plan_body(candidate, ["review_complete"])).status_code == 409
    assert compile_plan(client, plan_body({**candidate, "run_id":"a"*64}, ["in_review"])).status_code == 404
    assert compile_plan(client, plan_body({**candidate, "candidate_sha256":"0"*64}, ["in_review"])).status_code == 409
    assert client.post(ROUTE.replace("submission-001","unrelated") + "/plans/compile",
                       json=instruction, headers=headers("planner")).status_code == 404
    client.post(BASE + "/reviews/" + candidate["run_id"], headers=headers("reviewer"),
                json={"candidate_sha256": candidate["candidate_sha256"], "decision":"reject",
                      "rationale":"Changes are needed before approval."}).raise_for_status()
    assert compile_plan(client, instruction).status_code == 409
    assert client.get(ROUTE, headers=headers("reader")).json()["version"] == 0
