import logging
import re
from contextlib import asynccontextmanager

import sqlalchemy.exc
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse

from .config import settings
from .db import ensure_schema
from .routers import auth_users, data, schedule, sessions, targets
from .security import client_ip, rate_ok, verify_media_signature

log = logging.getLogger("insta_crm")

_MEDIA_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Sync (def) endpoints run in AnyIO's threadpool (default 40 threads),
    # and every one of them checks out a DB connection from a 15-connection
    # pool — a burst would queue 25 threads then fail on pool_timeout. Size
    # the pool to the threadpool (not the reverse) so latency stays flat.
    # MUST run inside the loop: this raises NoEventLoopError at import time.
    from anyio.to_thread import current_default_thread_limiter

    current_default_thread_limiter().total_tokens = 24

    settings.validate_production()
    if settings.AUTO_SCHEMA:
        ensure_schema()
    from .scraper import worker

    await worker.start()
    yield
    await worker.stop()


_docs = settings.DEBUG or not settings.is_production
app = FastAPI(
    title="Insta CRM API",
    docs_url="/docs" if _docs else None,
    redoc_url=None,
    openapi_url="/openapi.json" if _docs else None,
    lifespan=lifespan,
)

if settings.hosts_list:
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.hosts_list)

# CORS is registered at the bottom of this module on purpose: Starlette treats
# the last-added middleware as the outermost one, so error responses generated
# by the limiters (413/429) also carry CORS headers and the browser shows the
# real message instead of a misleading "blocked by CORS policy".


@app.middleware("http")
async def reject_nul_bytes(request, call_next):
    """Refuse NUL bytes before they ever reach a handler.

    `GET /activity?account=%00` used to hit the database and raise a server
    error; in a browser the 500 arrived without CORS headers, so the console
    reported a misleading "blocked by CORS policy" instead of the real cause.
    """
    if "\x00" in request.url.path or "%00" in request.url.query.lower():
        return JSONResponse(
            status_code=400,
            content={"detail": "Invalid character in the request."},
        )
    return await call_next(request)


@app.middleware("http")
async def limit_request_size(request, call_next):
    length = request.headers.get("content-length")
    if length:
        try:
            if int(length) > settings.MAX_BODY_BYTES:
                return JSONResponse(
                    status_code=413,
                    content={"detail": "Request body is too large."},
                )
        except ValueError:
            return JSONResponse(status_code=400, content={"detail": "Invalid Content-Length."})
    return await call_next(request)


@app.middleware("http")
async def limit_requests(request, call_next):
    """Per-IP abuse protection for every API path.

    Login and weblogin keep their stricter dedicated throttles; this is the
    backstop that stops a single client from hammering reads or write jobs.
    """
    if request.url.path == "/health":
        return await call_next(request)
    ip = client_ip(request)
    per_min = settings.RATE_LIMIT_PER_MINUTE
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        per_min = settings.RATE_LIMIT_WRITES_PER_MINUTE
    if not rate_ok(f"api:{ip}:{request.method}", per_min):
        return JSONResponse(
            status_code=429,
            content={"detail": "Too many requests. Slow down and retry."},
            headers={"Retry-After": "60"},
        )
    return await call_next(request)


@app.middleware("http")
async def security_headers(request, call_next):
    try:
        response = await call_next(request)
    except sqlalchemy.exc.TimeoutError:
        # DB pool exhausted (burst). A raw 500 is wrong: this is a capacity
        # condition, not a bug, and the client should retry, not panic.
        # Never leak the pool/DB detail to the client.
        response = JSONResponse(
            status_code=503,
            content={"detail": "Server busy. Please retry in a moment."},
            headers={"Retry-After": "5"},
        )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    path = request.url.path
    if path not in ("/docs", "/openapi.json") and not path.startswith("/media"):
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        )
        response.headers["Cache-Control"] = "no-store"
    elif path.startswith("/media"):
        response.headers["Cache-Control"] = "private, max-age=300"
    is_https = request.url.scheme == "https" or (
        settings.TRUST_PROXY
        and (request.headers.get("x-forwarded-proto") or "").lower() == "https"
    )
    if settings.is_production and is_https:
        response.headers["Strict-Transport-Security"] = (
            "max-age=31536000; includeSubDomains"
        )
    return response


@app.exception_handler(RequestValidationError)
async def validation_errors(request: Request, exc: RequestValidationError):
    """422 without echoing the submitted value (passwords must not come back)."""
    errors = []
    for err in exc.errors():
        errors.append(
            {
                "loc": [str(p) for p in err.get("loc", [])],
                "msg": err.get("msg", "Invalid value."),
                "type": err.get("type", "value_error"),
            }
        )
    return JSONResponse(status_code=422, content={"detail": errors})


@app.exception_handler(Exception)
async def unhandled_errors(request: Request, exc: Exception):
    log.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error."},
    )


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/media/{name}")
def media_file(name: str, request: Request):
    """Private media, reachable only through a short-lived signed URL.

    The old StaticFiles mount served every cookie-backed screenshot and target
    photo to anyone who knew (or guessed) the filename. Signatures are minted by
    the API when it serialises a media path; bare /media/<file> is rejected.
    """
    from .scraper.media_store import MEDIA_DIR

    if not _MEDIA_NAME.match(name) or ".." in name:
        raise HTTPException(status_code=404, detail="Not found.")
    if not verify_media_signature(
        name,
        request.query_params.get("e", ""),
        request.query_params.get("s", ""),
    ):
        raise HTTPException(status_code=403, detail="Media link expired or invalid.")
    base = MEDIA_DIR.resolve()
    path = (base / name).resolve()
    try:
        path.relative_to(base)
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found.") from None
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Not found.")
    return FileResponse(path, headers={"Content-Disposition": "inline"})


app.include_router(auth_users.router)
app.include_router(auth_users.users_router)
app.include_router(targets.router)
app.include_router(sessions.router)
app.include_router(data.router)
app.include_router(schedule.router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
    expose_headers=["Retry-After", "X-Security-Key-Required"],
    max_age=600,
)
