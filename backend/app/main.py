from contextlib import asynccontextmanager

import sqlalchemy.exc
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .config import settings
from .db import ensure_schema
from .routers import auth_users, data, schedule, sessions, targets


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Sync (def) endpoints run in AnyIO's threadpool (default 40 threads),
    # and every one of them checks out a DB connection from a 15-connection
    # pool — a burst would queue 25 threads then fail on pool_timeout. Size
    # the pool to the threadpool (not the reverse) so latency stays flat.
    # MUST run inside the loop: this raises NoEventLoopError at import time.
    from anyio.to_thread import current_default_thread_limiter

    current_default_thread_limiter().total_tokens = 24

    ensure_schema()
    from .scraper import worker

    await worker.start()
    yield
    await worker.stop()


app = FastAPI(title="Insta CRM API", docs_url="/docs", redoc_url=None, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)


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
    return response


@app.get("/health")
def health():
    return {"ok": True}


app.include_router(auth_users.router)
app.include_router(auth_users.users_router)
app.include_router(targets.router)
app.include_router(sessions.router)
app.include_router(data.router)
app.include_router(schedule.router)

from fastapi.staticfiles import StaticFiles
from .scraper.media_store import MEDIA_DIR

app.mount("/media", StaticFiles(directory=MEDIA_DIR), name="media")
