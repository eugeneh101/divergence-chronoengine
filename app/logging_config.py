"""Structured JSON logging with OpenTelemetry trace correlation and PII scrubbing."""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any

from app.pii_redactor import PiiRedactor, get_pii_redactor

_RESERVED_LOG_ATTRS = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "thread",
        "threadName",
        "taskName",
    }
)


def _current_trace_context() -> tuple[str | None, str | None]:
    """Read active OpenTelemetry trace/span IDs if tracing is active."""
    try:
        from opentelemetry import trace

        span = trace.get_current_span()
        ctx = span.get_span_context() if span else None
        if ctx and ctx.is_valid:
            return f"{ctx.trace_id:032x}", f"{ctx.span_id:016x}"
    except Exception:
        pass
    return None, None


class JsonLogFormatter(logging.Formatter):
    """Formats every Python log record as a PII-redacted structured JSON line."""

    def __init__(self, redactor: PiiRedactor | None = None) -> None:
        super().__init__()
        self._redactor = redactor

    def format(self, record: logging.LogRecord) -> str:
        redactor = self._redactor or get_pii_redactor()
        trace_id, span_id = _current_trace_context()

        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "severity": record.levelname,
            "logger": record.name,
            "message": redactor.redact_text(record.getMessage()).text,
        }
        if trace_id:
            payload["trace_id"] = trace_id
        if span_id:
            payload["span_id"] = span_id

        for key, value in record.__dict__.items():
            if key in _RESERVED_LOG_ATTRS or key.startswith("_"):
                continue
            payload[key] = redactor.redact_value(value)

        if record.exc_info:
            payload["exception"] = redactor.redact_text(
                self.formatException(record.exc_info)
            ).text

        return json.dumps(payload, default=str, ensure_ascii=False)


def configure_logging(level: int = logging.INFO) -> None:
    """Attach JsonLogFormatter to the `app` logger hierarchy (idempotent)."""
    app_logger = logging.getLogger("app")
    app_logger.setLevel(level)
    app_logger.propagate = False
    if any(
        isinstance(handler.formatter, JsonLogFormatter)
        for handler in app_logger.handlers
    ):
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonLogFormatter())
    app_logger.addHandler(handler)
