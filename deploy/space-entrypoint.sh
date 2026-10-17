#!/bin/sh
# Space entrypoint: virtual display first (same as restart_new.sh locally),
# then the API on the HF-mandated port.
set -e
Xvfb :99 -screen 0 1280x800x24 >/tmp/xvfb.log 2>&1 &
mkdir -p /srv/app/backend/media
exec python -m uvicorn app.main:app --app-dir /srv/app/backend \
    --host 0.0.0.0 --port 7860
