import asyncio
import logging
import os
import sys
from unittest.mock import Mock, patch
import pytest

from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from ontology_fusion import cli, mcp_server, telemetry
from ontology_fusion.telemetry import configure_telemetry, traced
from ontology_fusion.temporal import Scope
from ontology_fusion.worker import OutboxDispatcher, ProjectionWorker


def test_telemetry_is_opt_in_and_does_not_log_secret_exception_text(monkeypatch, caplog):
    monkeypatch.delenv("APPLICATIONINSIGHTS_CONNECTION_STRING", raising=False)
    assert configure_telemetry() is False

    @traced("sample.failure")
    def fail():
        raise ValueError("SECRET_SOURCE_PASSAGE")

    with pytest.raises(ValueError):
        fail()
    assert "stage_failed" in caplog.text
    assert "SECRET_SOURCE_PASSAGE" not in caplog.text


def test_telemetry_initialization_disables_content_capture(monkeypatch):
    monkeypatch.setenv("APPLICATIONINSIGHTS_CONNECTION_STRING", "InstrumentationKey=local-test-not-sent")
    monkeypatch.setenv("OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT", "true")
    monkeypatch.setattr(telemetry, "_initialized", False)
    logger = logging.getLogger("ontology_fusion")
    monkeypatch.setattr(logger, "level", logging.NOTSET)
    with patch("microsoft.opentelemetry.use_microsoft_opentelemetry") as setup:
        assert configure_telemetry() is True
        assert configure_telemetry() is True
        assert logger.level == logging.INFO
        setup.assert_called_once_with(enable_azure_monitor=True, logger_name="ontology_fusion")
    assert os.environ["OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT"] == "false"

def test_explicit_logger_level_and_retry_after_failed_initialization(monkeypatch):
    monkeypatch.setenv("APPLICATIONINSIGHTS_CONNECTION_STRING", "InstrumentationKey=local-test-not-sent")
    monkeypatch.setattr(telemetry, "_initialized", False)
    logger = logging.getLogger("ontology_fusion")
    monkeypatch.setattr(logger, "level", logging.ERROR)
    with patch("microsoft.opentelemetry.use_microsoft_opentelemetry", side_effect=[RuntimeError(), None]) as setup:
        with pytest.raises(RuntimeError):
            configure_telemetry()
        assert configure_telemetry() is True
        assert setup.call_count == 2 and logger.level == logging.ERROR


@pytest.mark.parametrize("live", [True, False])
def test_mcp_entrypoint_only_enables_exporter_for_live_host(monkeypatch, live):
    args = ["mcp", "--live", "--transport", "streamable-http"] if live else ["mcp"]
    monkeypatch.setattr(sys, "argv", args)
    with (patch.object(mcp_server, "configure_telemetry") as setup,
          patch.object(mcp_server, "create_runtime"), patch.object(mcp_server, "build_server") as server):
        mcp_server.main()
        assert setup.call_count == int(live)
        server.return_value.run.assert_called_once_with(transport="streamable-http" if live else "stdio")


def test_live_api_and_queue_cli_initialize_once(monkeypatch):
    monkeypatch.setenv("ENTRA_API_BEARER_TOKEN", "fixture")
    with (patch.object(telemetry, "configure_telemetry") as setup, patch.object(cli, "create_runtime"),
          patch("ontology_fusion.api.create_app"), patch("uvicorn.run")):
        cli.main(["--live", "serve"])
        setup.assert_called_once_with()
    for command in ("dispatch", "worker-once"):
        with (patch.object(telemetry, "configure_telemetry") as setup, patch.object(cli, "verifier_from_env"),
              patch.object(cli, "create_runtime", side_effect=RuntimeError("stop before connecting"))):
            with pytest.raises(RuntimeError, match="stop before connecting"):
                cli.main(["--live", command, "--knowledge-base", "insurance", "--submission-id", "submission-001"])
            setup.assert_called_once_with()


def test_worker_and_read_only_mcp_stages_export_only_fixed_names_and_error_classes(caplog):
    provider = TracerProvider()
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("test")
    secret = "PRIVATE_SUBMISSION_PASSAGE"
    scope = Scope("tenant", "insurance", secret)
    store, receiver, runtime = Mock(), Mock(), Mock()
    store.pending_outbox.return_value = []
    receiver.receive_messages.side_effect = RuntimeError(secret)
    runtime.local = True
    worker = ProjectionWorker(receiver, Mock(), authorize_scope=lambda scope: True, lock_renewer=Mock())
    server = mcp_server.build_server(runtime)
    with (patch("opentelemetry.trace.get_tracer", return_value=tracer),
          caplog.at_level(logging.INFO, logger="ontology_fusion")):
        assert OutboxDispatcher(store, Mock()).dispatch(scope) == 0
        with pytest.raises(RuntimeError):
            worker.run_once()
        with pytest.raises(mcp_server.ToolError):
            asyncio.run(server.call_tool("get_ontology", {"knowledge_base": secret}))
    spans = {s.name: s for s in exporter.get_finished_spans()}
    assert set(spans) == {"worker.poll", "outbox.dispatch", "mcp.get_ontology"}
    assert not spans["outbox.dispatch"].attributes
    assert spans["worker.poll"].status.status_code == StatusCode.ERROR
    assert spans["worker.poll"].attributes == {"error.type": "RuntimeError"}
    assert spans["mcp.get_ontology"].attributes == {"error.type": "PermissionError"}
    assert all(not s.events and not s.status.description for s in spans.values())
    records = [r for r in caplog.records if r.name == "ontology_fusion"]
    assert secret not in repr([r.__dict__ for r in records])
    assert {(r.stage, r.msg) for r in records if r.msg != "stage_started"} == {
        ("worker.poll", "stage_failed"), ("outbox.dispatch", "stage_completed"), ("mcp.get_ontology", "stage_failed")}
    provider.shutdown()
