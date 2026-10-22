"""ASGI middleware that correlates and logs every HTTP request.

Implemented as a plain ASGI middleware (not ``BaseHTTPMiddleware``) so file
responses and streaming responses keep working unchanged, and so every
response — including the 413/429 produced by the rate and size limiters —
gets an ``X-Request-ID`` header.
"""

from __future__ import annotations

import time

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .metrics import observe_request, route_label
from .observability import accept_request_id, log_access, set_request_id

# Probes, metric scrapes and media files are high-volume; logging each one
# hides real traffic.
_SKIP_LOG_PREFIXES = ("/media",)
_SKIP_LOG_PATHS = {"/health", "/ready", "/metrics"}


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        supplied = ""
        for name, value in scope.get("headers") or []:
            if name == b"x-request-id":
                supplied = value.decode("latin-1")
                break

        request_id = accept_request_id(supplied)
        set_request_id(request_id)
        started = time.perf_counter()
        status_code = 500

        async def send_with_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                headers = message.setdefault("headers", [])
                headers.append((b"x-request-id", request_id.encode("ascii")))
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            duration_s = time.perf_counter() - started
            # scope["route"] is set by Starlette on a match (including a 405
            # partial match); unmatched requests collapse to one label.
            observe_request(
                scope.get("method", "?"),
                route_label(scope),
                status_code,
                duration_s,
            )
            duration_ms = duration_s * 1000.0
            path = scope.get("path", "")
            if path not in _SKIP_LOG_PATHS and not path.startswith(_SKIP_LOG_PREFIXES):
                client = scope.get("client")
                log_access(
                    method=scope.get("method", "?"),
                    path=path,
                    status=status_code,
                    duration_ms=duration_ms,
                    client=client[0] if client else "-",
                    request_id=request_id,
                )
            set_request_id("")
