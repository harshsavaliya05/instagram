"""Prometheus metrics for the API.

The public edge (nginx) refuses ``/metrics``; Prometheus scrapes the backend
container directly over the private Compose network. Labels are therefore
allowed to carry route templates, but never raw URLs or usernames: an
unmatched path is collapsed to ``unmatched`` so a scanner cannot grow the
label set without bound.
"""

from __future__ import annotations

import secrets
import time
from typing import Mapping

from fastapi import Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

from .config import settings

_http_requests = Counter(
    "insta_crm_http_requests_total",
    "HTTP responses, by method, route template and status code.",
    ("method", "route", "status"),
)
_http_latency = Histogram(
    "insta_crm_http_request_duration_seconds",
    "HTTP request duration in seconds.",
    ("method", "route"),
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
)

_db_up = Gauge(
    "insta_crm_db_up",
    "1 when the API can execute a trivial query, 0 otherwise.",
)
_db_pool_checked_out = Gauge(
    "insta_crm_db_pool_checked_out",
    "Connections currently checked out of the SQLAlchemy pool.",
)
_db_pool_size = Gauge(
    "insta_crm_db_pool_size",
    "Current size of the SQLAlchemy pool, including overflow.",
)

_scheduler_paused = Gauge(
    "insta_crm_scheduler_paused",
    "1 when an admin paused the scraper.",
)
_scheduler_cycle_active = Gauge(
    "insta_crm_scheduler_cycle_active",
    "1 while a scraping cycle is running.",
)
_scheduler_heartbeat_age = Gauge(
    "insta_crm_scheduler_heartbeat_age_seconds",
    "Seconds since the running cycle last reported progress (0 when idle).",
)

_build_info = Gauge(
    "insta_crm_build_info",
    "Build identity; the value is always 1.",
    ("version", "commit"),
)
_build_info.labels(settings.APP_VERSION, settings.GIT_SHA or "unknown").set(1)


def route_label(scope: Mapping) -> str:
    """Return a bounded label for a request.

    Starlette sets ``scope["route"]`` (the matched Route object) before calling
    the endpoint, and the middleware sees the mutated scope afterwards. A 404
    has no route: using the raw path there would let anyone create unlimited
    label values, so all unmatched requests share one label.
    """
    route = scope.get("route")
    template = getattr(route, "path", None)
    if isinstance(template, str) and template:
        return template
    return "unmatched"


def observe_request(method: str, route: str, status: int, seconds: float) -> None:
    """Record one request. Never raise into the response path."""
    try:
        _http_requests.labels(
            method=method or "?", route=route, status=str(status)
        ).inc()
        _http_latency.labels(method=method or "?", route=route).observe(
            max(0.0, seconds)
        )
    except Exception:  # pragma: no cover - metrics must not break a request
        pass


def metrics_token_ok(headers: Mapping[str, str], expected: str) -> bool:
    """Accept ``Bearer`` or ``X-Metrics-Token`` when a token is configured.

    An empty configured token disables authentication: the endpoint is only
    reachable from the private network and is blocked by nginx anyway.
    """
    if not expected:
        return True
    supplied = headers.get("x-metrics-token", "") or ""
    authorization = headers.get("authorization", "") or ""
    if authorization.lower().startswith("bearer "):
        supplied = authorization[7:].strip()
    # Compare bytes so a non-ASCII token cannot raise TypeError (and 500).
    return secrets.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8"))


def _refresh_runtime_gauges() -> None:
    """Sample cheap state once per scrape (Prometheus default: every 15 s)."""
    from .db import engine

    pool = engine.pool
    try:
        checked_out = pool.checkedout()
        size = pool.size()
        overflow = max(0, pool.overflow())
        _db_pool_checked_out.set(checked_out)
        _db_pool_size.set(size + overflow)
        pool_full = checked_out >= size + overflow
    except Exception:  # pragma: no cover - non-pooled test engines
        pool_full = False

    # Avoid queueing behind a saturated pool (pool_timeout is 30 s): the
    # scrape would time out and look like an outage. The pool gauges above
    # already expose that condition.
    if not pool_full:
        from sqlalchemy import text

        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            _db_up.set(1)
        except Exception:
            _db_up.set(0)

    try:
        from .scraper.scheduler import STATUS

        _scheduler_paused.set(1 if STATUS.paused else 0)
        _scheduler_cycle_active.set(1 if STATUS.cycle_active else 0)
        heartbeat = STATUS.heartbeat or 0.0
        _scheduler_heartbeat_age.set(
            max(0.0, time.time() - heartbeat) if heartbeat else 0.0
        )
    except Exception:  # pragma: no cover - scheduler import is always present
        pass


def render_metrics() -> Response:
    """Collect live gauges and return the Prometheus text exposition."""
    _refresh_runtime_gauges()
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
