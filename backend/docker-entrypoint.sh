#!/bin/sh
# Virtual display for headful logins, then schema/seed, then the API.
# Must stay single-worker: the general API limiter is process-local. The login
# lock itself is in Postgres and works across workers/restarts.
set -eu

Xvfb :99 -screen 0 1280x800x24 >/tmp/xvfb.log 2>&1 &

# In Docker the separate `migrate` service runs app.seed as the schema owner;
# the API then starts with AUTO_SCHEMA=false and a DML-only DB role.
if [ "${AUTO_SCHEMA:-true}" = "true" ]; then
    python -m app.migrate
    python -m app.seed
fi

exec uvicorn app.main:app \
    --host 0.0.0.0 \
    --port 8000 \
    --workers 1 \
    --proxy-headers \
    --forwarded-allow-ips='*' \
    --no-server-header \
    --timeout-graceful-shutdown 30
