"""Request correlation and production logging.

Every HTTP request gets an ID. It is:

- taken from an inbound ``X-Request-ID`` when a trusted proxy supplied one,
  otherwise generated;
- stored in a ``ContextVar`` so every log line emitted while handling the
  request carries it automatically;
- returned in the ``X-Request-ID`` response header and in 5xx bodies, so a
  user can quote one value and support can find the exact request.

Logs are one JSON object per line in production (ready for Loki, CloudWatch,
Datadog, or ``docker logs`` + jq) and compact human-readable lines in
development. No third-party dependency is needed.
"""

from __future__ import annotations

import json
import logging
import re
import sys
import time
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone

STARTED_AT = time.time()

# 8-64 chars keeps a hostile header from bloating every log line, and the
# character set keeps it safe to echo back in a response header.
_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")

request_id_var: ContextVar[str] = ContextVar("request_id", default="")


def new_request_id() -> str:
    return uuid.uuid4().hex


def accept_request_id(value: str | None) -> str:
    """Use the caller's ID only when it is safe to reflect in logs/headers."""
    if value and _REQUEST_ID.fullmatch(value):
        return value
    return new_request_id()


def set_request_id(value: str) -> None:
    request_id_var.set(value)


def get_request_id() -> str:
    return request_id_var.get()


class RequestIdFilter(logging.Filter):
    """Ensure every record has a request_id attribute (formatters rely on it)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not getattr(record, "request_id", ""):
            record.request_id = get_request_id() or "-"
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", "") or get_request_id() or "-",
        }
        for key in ("event", "method", "path", "status", "duration_ms", "client"):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


class TextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        request_id = getattr(record, "request_id", "") or get_request_id() or "-"
        line = (
            f"{self.formatTime(record, '%H:%M:%S')} "
            f"{record.levelname:<7} [{request_id[:8]:<8}] "
            f"{record.name}: {record.getMessage()}"
        )
        if record.exc_info:
            line += "\n" + self.formatException(record.exc_info)
        return line


def configure_logging(level: str = "INFO", json_logs: bool = False) -> None:
    """Install the process-wide handler exactly once per worker."""
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(RequestIdFilter())
    handler.setFormatter(JsonFormatter() if json_logs else TextFormatter())

    root = logging.getLogger()
    for existing in list(root.handlers):
        root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(getattr(logging, level.upper(), logging.INFO))

    # We emit a richer access line ourselves (status + latency + request ID).
    logging.getLogger("uvicorn.access").disabled = True
    # Send uvicorn's own startup/shutdown lines through the same formatter, so
    # a production log stream is pure JSON and not half plain text.
    for name in ("uvicorn", "uvicorn.error"):
        logger = logging.getLogger(name)
        logger.handlers[:] = []
        logger.propagate = True
    logging.getLogger("urllib3").setLevel(logging.WARNING)


_access = logging.getLogger("insta_crm.access")


def log_access(
    method: str,
    path: str,
    status: int,
    duration_ms: float,
    client: str,
    request_id: str,
) -> None:
    _access.info(
        "%s %s -> %s (%.1f ms)",
        method,
        path,
        status,
        duration_ms,
        extra={
            "event": "http_request",
            "method": method,
            "path": path,
            "status": status,
            "duration_ms": round(duration_ms, 1),
            "client": client,
            "request_id": request_id,
        },
    )
