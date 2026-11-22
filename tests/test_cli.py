"""Exercise every application command with one business submission.

Live command tests replace credentials and network boundaries. They verify CLI
wiring, not cloud availability, permissions, model quality, or live execution.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from rdflib import Graph

from ontology_fusion import cli
from ontology_fusion.auth import demo_principal
from ontology_fusion.contracts import ReviewRecord
from ontology_fusion.runtime import create_runtime

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "examples/submission"
ONTOLOGY = ROOT / "ontology/baseline"
BINDINGS = ONTOLOGY / "fabric-bindings.json"
SCOPE_ARGS = ["--knowledge-base", "insurance", "--submission-id", "submission-001"]
COMMANDS = (
    "demo", "doctor", "validate", "serve", "create-analyzer", "ingest",
    "fabric-ingest", "fabric-read", "approve", "correct", "project", "chat",
    "feedback", "discover", "reconcile", "release", "dispatch", "worker-once",
)


def invoke(capsys, data: Path, command: list[str], *, live: bool = False):
    args = ["--project", str(ROOT), "--data", str(data)]
    if live:
        args.append("--live")
    result = cli.main(args + command)
    assert result == 0
    return json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("command", COMMANDS)
def test_every_cli_subcommand_has_executable_help(command, capsys):
    with pytest.raises(SystemExit) as stopped:
        cli.main([command, "--help"])
    assert stopped.value.code == 0
    assert "usage:" in capsys.readouterr().out


def test_cli_doctor_reports_presence_without_echoing_credentials(monkeypatch, capsys, tmp_path):
    marker = "test-only-secret-value-not-for-output"
    monkeypatch.setenv("ENTRA_OBO_CLIENT_SECRET", marker)
    monkeypatch.setenv("AZURE_SQL_SERVER", "example.database.windows.net")
    report = invoke(capsys, tmp_path, ["doctor"])
    assert report["configuration_present"]["ENTRA_OBO_CLIENT_SECRET"] is True
    assert marker not in json.dumps(report)
    assert report["network_checks"] == "not_performed"


def test_cli_demo_runs_and_replays_single_submission(capsys, tmp_path):
    command = ["demo", "--output", str(tmp_path / "demo")]
    report = invoke(capsys, tmp_path, command)
    assert report["sample_count"] == 1
    assert report["live_services_called"] is False
    assert report["temporal_checks"] == {
        "past_knowledge_august_limit": "2000000",
        "current_knowledge_august_limit": "3000000",
        "current_knowledge_march_limit": "2000000",
    }
    assert invoke(capsys, tmp_path, command) == report


def test_cli_local_governance_ingestion_graph_chat_and_feedback(capsys, tmp_path):
    data = tmp_path / "data"
    validated = invoke(capsys, data, ["validate", "--ontology", str(ONTOLOGY), "--output", str(tmp_path / "validation")])
    assert (tmp_path / "validation/extraction.schema.json").exists()
    assert len(Graph().parse(tmp_path / "validation/shapes.ttl", format="turtle")) > 0
    reconciled = invoke(capsys, data, ["reconcile", "--corpus", str(SAMPLE / "corpus-ontology.ttl"),
        "--fabric", str(SAMPLE / "fabric-ontology.ttl"), "--output", str(tmp_path / "reconciled")])
    assert reconciled["conflicts"] == 0
    review_file = tmp_path / "ontology-review.json"
    review_file.write_text(json.dumps({"candidate_sha256": validated["sha256"], "decision": "approve",
        "rationale": "Explicit synthetic ontology approval for the single submission CLI test"}))
    released = invoke(capsys, data, ["release", "--ontology", str(ONTOLOGY), "--review", str(review_file),
        "--conflicts", str(tmp_path / "reconciled/reconciliation.json"), "--knowledge-base", "insurance", "--output", str(tmp_path / "released")])
    assert released["sha256"] == validated["sha256"]

    candidate = invoke(capsys, data, ["ingest", *SCOPE_ARGS, "--document", str(SAMPLE / "submission.md"),
        "--content-type", "text/markdown", "--document-id", "submission-001"])
    assert candidate["status"] == "review_required"
    assert not candidate["errors"]
    approved = invoke(capsys, data, ["approve", *SCOPE_ARGS, "--run-id", candidate["run_id"],
        "--digest", candidate["candidate_sha256"], "--decision", "approve", "--rationale", "Verified the one synthetic submission evidence"])
    assert approved["status"] == "committed"
    structured = invoke(capsys, data, ["fabric-ingest", *SCOPE_ARGS, "--snapshot", str(SAMPLE / "fabric-snapshot.json"), "--bindings", str(BINDINGS)])
    assert structured["status"] == "review_required"
    invoke(capsys, data, ["approve", *SCOPE_ARGS, "--run-id", structured["run_id"],
        "--digest", structured["candidate_sha256"], "--decision", "approve", "--rationale", "Verified paired Fabric source row and ontology mapping"])

    request_file = tmp_path / "chat-request.json"
    request_file.write_text(json.dumps({"knowledge_base": "insurance", "submission_id": "submission-001",
        "question": "What is the each occurrence limit?", "valid_at": "2026-08-01T00:00:00Z", "known_at": "2099-01-01T00:00:00Z"}))
    before = invoke(capsys, data, ["chat", "--request", str(request_file)])
    assert "2000000" in before["text"]
    assert before["mode"] == "local_evidence"
    feedback_file = tmp_path / "feedback-request.json"
    feedback_file.write_text(json.dumps({"knowledge_base": "insurance", "submission_id": "submission-001",
        "answer_id": before["answer_id"], "category": "wrong_fact", "comment": "The E-01 endorsement changes the each occurrence limit.",
        "proposed_value": "3000000", "command_id": "cli-single-submission-feedback"}))
    feedback = invoke(capsys, data, ["feedback", "--request", str(feedback_file)])
    assert feedback["status"] == "review_required"
    correction = invoke(capsys, data, ["correct", *SCOPE_ARGS, "--run-id", candidate["run_id"],
        "--field", "eachOccurrenceLimit", "--value", "3000000",
        "--quote", "Endorsement E-01 increases the each occurrence limit to $3,000,000 USD effective 2026-07-01.",
        "--valid-from", "2026-07-01T00:00:00Z", "--feedback-id", feedback["feedback_id"]])
    assert correction["status"] == "review_required"
    invoke(capsys, data, ["approve", *SCOPE_ARGS, "--run-id", correction["run_id"], "--digest", correction["candidate_sha256"],
        "--decision", "approve", "--rationale", "Verified the E-01 endorsement quote and effective date"])
    projected = invoke(capsys, data, ["project", *SCOPE_ARGS, "--valid-at", "2026-08-01T00:00:00Z", "--known-at", "2099-01-01T00:00:00Z"])
    assert projected["snapshot_triples"] > 0
    assert (data / "artifacts" / projected["history_key"]).exists()
    after = invoke(capsys, data, ["chat", "--request", str(request_file)])
    limit = next(c for c in after["citations"] if c["title"] == "eachOccurrenceLimit")
    assert "3000000" in limit["text"]


@pytest.mark.parametrize("command", [
    ["create-analyzer"],
    ["discover", "--markdown", str(SAMPLE / "submission.md"), "--source-id", "submission-001", "--output", "unused"],
    ["fabric-read", *SCOPE_ARGS, "--policy-number", "GL-2026-001"],
    ["dispatch", *SCOPE_ARGS],
    ["worker-once", *SCOPE_ARGS],
])
def test_cloud_only_cli_commands_fail_without_live_opt_in(command, monkeypatch, capsys):
    factory = Mock(side_effect=AssertionError("cloud runtime should not be constructed"))
    monkeypatch.setattr(cli, "create_runtime", factory)
    with pytest.raises(SystemExit) as stopped:
        cli.main(command)
    assert stopped.value.code == 2
    assert "requires --live" in capsys.readouterr().err
    factory.assert_not_called()


def install_live_test_boundary(monkeypatch, runtime):
    principal = demo_principal()
    verifier = Mock()
    verifier.verify.return_value = principal
    monkeypatch.setattr(cli, "verifier_from_env", lambda: verifier)
    monkeypatch.setenv("ENTRA_API_BEARER_TOKEN", "offline-cli-boundary-token")
    monkeypatch.setattr(cli, "create_runtime", lambda *args, **kwargs: runtime)
    return principal, verifier


def test_create_analyzer_and_discover_cli_wiring_with_injected_model(monkeypatch, capsys, tmp_path):
    runtime = create_runtime(ROOT, tmp_path / "runtime")
    namespace = runtime.pipeline.bundle.profile.namespace
    model_calls = []
    class ProposalModel:
        def complete_json(self, messages, schema, name):
            model_calls.append(name)
            markdown = messages[-1]["content"]
            quote = "Policy Number"
            start = markdown.index(quote)
            return {"concepts": [{"iri": namespace + "Policy", "kind": "Class", "label": "Policy",
                "definition": "An insurance contract identified by its policy number.", "domain": None, "range": None,
                "quote": quote, "start": start, "end": start + len(quote)}]}
    runtime.pipeline.model = ProposalModel()
    runtime.pipeline.parser = SimpleNamespace(create_analyzer=Mock(return_value={"status": "ready"}))
    _, verifier = install_live_test_boundary(monkeypatch, runtime)
    definition = ROOT / "config/content-analyzer.json"
    assert invoke(capsys, tmp_path, ["create-analyzer", "--definition", str(definition)], live=True)["status"] == "ready"
    runtime.pipeline.parser.create_analyzer.assert_called_once_with(runtime.pipeline.analyzer_id, json.loads(definition.read_text()))
    discovered = invoke(capsys, tmp_path, ["discover", "--markdown", str(SAMPLE / "submission.md"), "--source-id", "submission-001", "--output", str(tmp_path / "discovered")], live=True)
    assert discovered == {"status": "review_required", "concept_count": 1}
    assert model_calls == ["ontology_proposals"]
    assert len(Graph().parse(tmp_path / "discovered/corpus.ttl", format="turtle")) == 3
    proposals = json.loads((tmp_path / "discovered/proposals.json").read_text())
    assert proposals[0]["evidence"][0]["source_id"] == "submission-001"
    assert verifier.verify.call_count == 2
    verifier.verify.assert_called_with("offline-cli-boundary-token")
    runtime.pipeline.store.close()


def test_fabric_read_cli_binds_verified_principal_and_stages_same_snapshot(monkeypatch, capsys, tmp_path):
    from ontology_fusion.integrations import fabric_sql, http
    import azure.identity

    runtime = create_runtime(ROOT, tmp_path / "runtime")
    principal, verifier = install_live_test_boundary(monkeypatch, runtime)
    snapshot = json.loads((SAMPLE / "fabric-snapshot.json").read_text())
    reader = SimpleNamespace(read_snapshot=Mock(return_value=snapshot))
    factory = Mock(return_value=lambda: None)
    monkeypatch.setattr(fabric_sql, "FabricSQLReader", Mock(return_value=reader))
    monkeypatch.setattr(fabric_sql, "sql_connection_factory", factory)
    monkeypatch.setattr(http, "azure_token_provider", lambda credential: "injected-token-provider")
    monkeypatch.setattr(azure.identity, "DefaultAzureCredential", lambda: "injected-credential")
    monkeypatch.setenv("FABRIC_SQL_SERVER", "example.datawarehouse.fabric.microsoft.com")
    monkeypatch.setenv("FABRIC_SQL_DATABASE", "Insurance")
    staged = invoke(capsys, tmp_path, ["fabric-read", *SCOPE_ARGS, "--policy-number", "GL-2026-001", "--bindings", str(BINDINGS)], live=True)
    assert staged["status"] == "review_required"
    reader.read_snapshot.assert_called_once_with(principal.tenant_id, "GL-2026-001", knowledge_base="insurance", submission_id="submission-001")
    factory.assert_called_once_with("example.datawarehouse.fabric.microsoft.com", "Insurance", "injected-token-provider")
    verifier.verify.assert_called_once()
    runtime.pipeline.store.close()


def test_dispatch_and_worker_cli_use_actual_outbox_and_projection_with_fake_broker(monkeypatch, capsys, tmp_path):
    import azure.identity
    import azure.servicebus

    runtime = create_runtime(ROOT, tmp_path / "runtime")
    principal, verifier = install_live_test_boundary(monkeypatch, runtime)
    pipe = runtime.pipeline
    candidate = pipe.stage(principal, "insurance", "submission-001", "submission-001", (SAMPLE / "submission.md").read_bytes(), "text/markdown")
    pipe.approve(principal, "insurance", "submission-001", candidate["run_id"], ReviewRecord(candidate_sha256=candidate["candidate_sha256"], decision="approve", rationale="Verified synthetic source for offline CLI queue test"))
    sent, completed, broker_calls = [], [], []
    sender = SimpleNamespace(send_messages=lambda message, **kwargs: sent.append(message))
    receiver = SimpleNamespace(
        receive_messages=lambda **kwargs: [SimpleNamespace(body=list(message.body), message_id=message.message_id, delivery_count=1, auto_renew_error=None) for message in sent[:kwargs["max_message_count"]]],
        complete_message=lambda message: completed.append(message.message_id),
        abandon_message=lambda message: pytest.fail("projection should succeed"),
        dead_letter_message=lambda *args, **kwargs: pytest.fail("valid event should not be dead-lettered"),
    )
    class Broker:
        def __init__(self, namespace, credential):
            broker_calls.append((namespace, credential))
        def __enter__(self):
            return self
        def __exit__(self, *exc):
            return False
        @contextmanager
        def get_queue_sender(self, **kwargs):
            assert kwargs["queue_name"] == "ontology-projections"
            yield sender
        @contextmanager
        def get_queue_receiver(self, **kwargs):
            assert kwargs["queue_name"] == "ontology-projections"
            assert kwargs["prefetch_count"] == 0
            assert kwargs["receive_mode"] == azure.servicebus.ServiceBusReceiveMode.PEEK_LOCK
            yield receiver
    monkeypatch.setattr(azure.identity, "ManagedIdentityCredential", lambda **kwargs: "injected-managed-identity")
    monkeypatch.setattr(azure.servicebus, "ServiceBusClient", Broker)
    monkeypatch.setattr(azure.servicebus, "AutoLockRenewer", lambda **kwargs: SimpleNamespace(register=lambda *a, **kw: None, close=lambda: None))
    monkeypatch.setenv("SERVICE_BUS_NAMESPACE", "example.servicebus.windows.net")
    monkeypatch.setenv("SERVICE_BUS_QUEUE", "ontology-projections")
    dispatched = invoke(capsys, tmp_path, ["dispatch", *SCOPE_ARGS], live=True)
    assert dispatched["sent"] == len(sent) > 0
    result = invoke(capsys, tmp_path, ["worker-once", *SCOPE_ARGS], live=True)
    assert result["completed"] == len(completed) > 0
    assert result["dead_lettered"] == result["abandoned"] == result["settlement_failed"] == 0
    assert len(broker_calls) == verifier.verify.call_count == 2
    assert list((runtime.data / "artifacts/projections").rglob("*.nq"))
    runtime.pipeline.store.close()


def test_serve_cli_wires_app_and_rejects_public_local_bind(monkeypatch, tmp_path, capsys):
    import uvicorn
    from ontology_fusion import api, telemetry

    runtime = SimpleNamespace(pipeline=SimpleNamespace())
    monkeypatch.setattr(cli, "create_runtime", lambda *a, **k: runtime)
    create_app = Mock(return_value="injected-asgi-app")
    runner = Mock()
    monkeypatch.setattr(api, "create_app", create_app)
    monkeypatch.setattr(telemetry, "configure_telemetry", lambda: None)
    monkeypatch.setattr(uvicorn, "run", runner)
    assert cli.main(["--data", str(tmp_path), "serve", "--port", "8042"]) == 0
    create_app.assert_called_once_with(runtime)
    runner.assert_called_once_with("injected-asgi-app", host="127.0.0.1", port=8042)
    with pytest.raises(SystemExit) as stopped:
        cli.main(["--data", str(tmp_path), "serve", "--host", "0.0.0.0"])
    assert stopped.value.code == 2
    assert "loopback" in capsys.readouterr().err
