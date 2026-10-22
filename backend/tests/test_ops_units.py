"""Offline tests for the production plumbing: request IDs, logging, probes.

No network, no database: the ASGI middleware is exercised with a fake app.
"""

import asyncio
import json
import logging
from types import SimpleNamespace

from fastapi import HTTPException
from fastapi.responses import Response
from prometheus_client import REGISTRY
from starlette.requests import Request

from app import main, metrics
from app.config import Settings, settings
from app.middleware import RequestContextMiddleware
from app.observability import (
    JsonFormatter,
    RequestIdFilter,
    accept_request_id,
    get_request_id,
    new_request_id,
    set_request_id,
)


def test_generated_request_id_is_hex():
    value = new_request_id()
    assert len(value) == 32
    assert all(ch in "0123456789abcdef" for ch in value)


def test_safe_request_id_is_preserved():
    assert accept_request_id("abc12345") == "abc12345"
    assert accept_request_id("trace.id-42_x") == "trace.id-42_x"


def test_hostile_request_id_is_replaced():
    for bad in ("short", "a" * 65, "abc def", "abc\r\nX-Evil: 1", "", None):
        value = accept_request_id(bad)
        assert value != bad
        assert len(value) == 32


def test_json_log_carries_request_id():
    set_request_id("feedface1234")
    try:
        record = logging.LogRecord(
            "insta_crm", logging.INFO, __file__, 1, "hello %s", ("world",), None
        )
        RequestIdFilter().filter(record)
        payload = json.loads(JsonFormatter().format(record))
    finally:
        set_request_id("")
    assert payload["message"] == "hello world"
    assert payload["request_id"] == "feedface1234"
    assert payload["level"] == "INFO"
    assert payload["logger"] == "insta_crm"


def test_middleware_echoes_request_id():
    sent = []

    async def fake_app(scope, receive, send):
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def send(message):
        sent.append(message)

    async def call():
        middleware = RequestContextMiddleware(fake_app)
        await middleware(
            {
                "type": "http",
                "method": "GET",
                "path": "/targets",
                "headers": [(b"x-request-id", b"trace-1234")],
                "client": ("127.0.0.1", 1234),
            },
            lambda: None,
            send,
        )

    asyncio.run(call())
    assert sent[0]["status"] == 204
    assert (b"x-request-id", b"trace-1234") in sent[0]["headers"]
    assert get_request_id() == ""  # cleared after the request


def test_health_and_version_payloads():
    h = main.health()
    assert h["ok"] is True
    assert "version" in h and "uptime_sec" in h

    v = main.version()
    assert v["name"] == "Insta CRM API"
    assert "commit" in v and "python" in v


def test_production_validation_refuses_short_secret():
    s = Settings(APP_ENV="production", JWT_SECRET="short", ALLOWED_HOSTS="example.com")
    try:
        s.validate_production()
    except RuntimeError:
        pass
    else:
        raise AssertionError("short JWT_SECRET must be refused in production")


def test_production_validation_requires_hosts():
    s = Settings(APP_ENV="production", JWT_SECRET="x" * 40, ALLOWED_HOSTS="")
    try:
        s.validate_production()
    except RuntimeError:
        pass
    else:
        raise AssertionError("ALLOWED_HOSTS must be required in production")


def test_production_validation_accepts_sane_config():
    s = Settings(
        APP_ENV="production",
        DEBUG=False,
        JWT_SECRET="x" * 40,
        ALLOWED_HOSTS="crm.example.com",
        CORS_ORIGINS="https://crm.example.com",
    )
    s.validate_production()  # must not raise


# --- Prometheus metrics -----------------------------------------------------


def test_route_label_uses_the_matched_template():
    scope = {"route": SimpleNamespace(path="/users/{username}")}
    assert metrics.route_label(scope) == "/users/{username}"


def test_route_label_bounds_unmatched_paths():
    # A scanner must not be able to create one time series per random URL.
    assert metrics.route_label({"path": "/wp-login.php"}) == "unmatched"
    assert metrics.route_label({}) == "unmatched"


def test_metrics_token_is_optional_and_accepts_both_headers():
    assert metrics.metrics_token_ok({}, "") is True
    assert metrics.metrics_token_ok({"authorization": "Bearer s3cret"}, "s3cret") is True
    assert metrics.metrics_token_ok({"x-metrics-token": "s3cret"}, "s3cret") is True
    assert metrics.metrics_token_ok({"authorization": "Bearer wrong"}, "s3cret") is False
    assert metrics.metrics_token_ok({}, "s3cret") is False


def test_observe_request_increments_the_counter():
    labels = {"method": "GET", "route": "/metrics-unit-test", "status": "204"}
    before = REGISTRY.get_sample_value("insta_crm_http_requests_total", labels) or 0.0
    metrics.observe_request("GET", "/metrics-unit-test", 204, 0.012)
    after = REGISTRY.get_sample_value("insta_crm_http_requests_total", labels)
    assert after == before + 1


def _metrics_request(headers: dict[str, str] | None = None) -> Request:
    raw = [(key.lower().encode(), value.encode()) for key, value in (headers or {}).items()]
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/metrics",
            "raw_path": b"/metrics",
            "query_string": b"",
            "headers": raw,
            "scheme": "http",
            "server": ("testserver", 80),
            "client": ("127.0.0.1", 1234),
        }
    )


def test_metrics_endpoint_rejects_a_missing_token(monkeypatch):
    monkeypatch.setattr(settings, "METRICS_TOKEN", "s3cret")
    try:
        main.metrics_endpoint(_metrics_request())
    except HTTPException as exc:
        assert exc.status_code == 403
    else:
        raise AssertionError("metrics must require the configured token")


def test_metrics_endpoint_accepts_the_bearer_token(monkeypatch):
    monkeypatch.setattr(settings, "METRICS_TOKEN", "s3cret")
    monkeypatch.setattr(main, "render_metrics", lambda: Response(b"ok"))
    response = main.metrics_endpoint(_metrics_request({"authorization": "Bearer s3cret"}))
    assert response.body == b"ok"
