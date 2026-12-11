"""Structured JSON logging, intent/outcome capture, PII redaction and tracing.

* Every log line is a single JSON object (Cloud Logging parses these natively).
* PII (emails, phone numbers, card-like and SSN-like numbers) is redacted
  BEFORE anything is logged or attached to a trace span.
* OpenTelemetry spans wrap every tool call so intent -> outcome is visible in
  Cloud Trace (ADK already emits spans for agent/LLM calls; ours nest inside).
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import sys
import time
from typing import Any, Iterator

try:  # opentelemetry-api ships as a google-adk dependency.
    from opentelemetry import trace

    _tracer = trace.get_tracer("capacity_concierge")
except ImportError:  # pragma: no cover - keeps unit tests dependency-light.
    _tracer = None

_PII_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[REDACTED_EMAIL]"),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[REDACTED_SSN]"),
    (re.compile(r"\b(?:\d[ -]?){13,16}\b"), "[REDACTED_CARD]"),
    (re.compile(r"(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}\b"), "[REDACTED_PHONE]"),
]


def redact(value: Any) -> Any:
    """Recursively redacts PII from strings, dicts and lists."""
    if isinstance(value, str):
        for pattern, replacement in _PII_PATTERNS:
            value = pattern.sub(replacement, value)
        return value
    if isinstance(value, dict):
        return {k: redact(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    return value


class JsonFormatter(logging.Formatter):
    """Formats log records as one-line JSON with Cloud Logging field names."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "severity": record.levelname,
            "message": redact(record.getMessage()),
            "logger": record.name,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(record.created)),
        }
        extra = getattr(record, "fields", None)
        if extra:
            payload.update(redact(extra))
        return json.dumps(payload, default=str)


def get_logger(name: str = "capacity_concierge") -> logging.Logger:
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


log = get_logger()


def log_event(event: str, **fields: Any) -> None:
    """Emits a structured, redacted log event."""
    log.info(event, extra={"fields": {"event": event, **fields}})


@contextlib.contextmanager
def traced_tool(tool_name: str, intent: str, args: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Traces a tool call and logs intent (before) and outcome (after).

    Usage:
        with traced_tool("check_quota", "check headroom", args) as outcome:
            ...
            outcome["status"] = "ok"
    """
    outcome: dict[str, Any] = {}
    safe_args = redact(args)
    start = time.perf_counter()
    log_event("tool.intent", tool=tool_name, intent=intent, args=safe_args)
    span_cm = _tracer.start_as_current_span(f"tool.{tool_name}") if _tracer else contextlib.nullcontext()
    with span_cm as span:
        if span is not None:
            span.set_attribute("tool.name", tool_name)
            span.set_attribute("tool.intent", intent)
            span.set_attribute("tool.args", json.dumps(safe_args, default=str))
        try:
            yield outcome
        except Exception as exc:  # Log and re-raise so callers see real failures.
            outcome.setdefault("status", "exception")
            outcome["error"] = type(exc).__name__
            raise
        finally:
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            safe_outcome = redact(outcome)
            if span is not None:
                span.set_attribute("tool.status", str(safe_outcome.get("status", "unknown")))
                span.set_attribute("tool.latency_ms", latency_ms)
            log_event("tool.outcome", tool=tool_name, latency_ms=latency_ms, outcome=safe_outcome)
