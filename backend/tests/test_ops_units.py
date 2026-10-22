"""Offline tests for the production plumbing: request IDs, logging, probes.

No network, no database: the ASGI middleware is exercised with a fake app.
"""

import asyncio
import json
import logging

from app import main
from app.config import Settings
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
