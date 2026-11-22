import logging
from unittest.mock import patch
import pytest

from ontology_fusion.telemetry import configure_telemetry, traced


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
    logger = logging.getLogger("ontology_fusion")
    monkeypatch.setattr(logger, "level", logging.NOTSET)
    with patch("microsoft.opentelemetry.use_microsoft_opentelemetry") as setup:
        assert configure_telemetry() is True
        assert logger.level == logging.INFO
        setup.assert_called_once_with(enable_azure_monitor=True, logger_name="ontology_fusion")
    import os
    assert os.environ["OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT"] == "false"
