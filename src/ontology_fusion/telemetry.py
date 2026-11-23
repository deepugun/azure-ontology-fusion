"""Explicit opt-in telemetry; never records raw prompts, passages or access tokens."""
import os
import inspect
import logging
from functools import wraps
from contextlib import contextmanager
from threading import Lock


_configure_lock = Lock()
_initialized = False


@contextmanager
def stage_span(name):
    """Record stage names and error classes; never arbitrary arguments or exception text."""
    try:
        from opentelemetry import trace
        context = trace.get_tracer("ontology_fusion").start_as_current_span(name, record_exception=False, set_status_on_exception=False)
    except ImportError:
        from contextlib import nullcontext
        context = nullcontext()
    logger = logging.getLogger("ontology_fusion")
    with context as span:
        logger.info("stage_started", extra={"stage": name})
        try:
            yield
        except Exception as exc:
            if span is not None:
                from opentelemetry.trace import Status, StatusCode
                span.set_status(Status(StatusCode.ERROR))
                span.set_attribute("error.type", type(exc).__name__)
            logger.warning("stage_failed", extra={"stage": name, "error_class": type(exc).__name__})
            raise
        else:
            logger.info("stage_completed", extra={"stage": name})


def traced(name):
    def decorate(function):
        if inspect.iscoroutinefunction(function):
            @wraps(function)
            async def asynchronous(*args, **kwargs):
                with stage_span(name):
                    return await function(*args, **kwargs)
            return asynchronous
        @wraps(function)
        def synchronous(*args, **kwargs):
            with stage_span(name):
                return function(*args, **kwargs)
        return synchronous
    return decorate


def configure_telemetry():
    """Enable the exporter once per process when an Application Insights destination is supplied."""
    global _initialized
    with _configure_lock:
        if _initialized:
            return True
        if not os.getenv("APPLICATIONINSIGHTS_CONNECTION_STRING"):
            return False
        os.environ["OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT"] = "false"
        from microsoft.opentelemetry import use_microsoft_opentelemetry
        use_microsoft_opentelemetry(enable_azure_monitor=True, logger_name="ontology_fusion")
        logger = logging.getLogger("ontology_fusion")
        if logger.level == logging.NOTSET:
            logger.setLevel(logging.INFO)
        _initialized = True
        return True
