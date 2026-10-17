#!/usr/bin/env bash
# Safe restart: only when no long scroll is in flight.
set -u
cd /home/harsh/insta-crm/backend
fuser -k 8000/tcp 2>/dev/null
sleep 2
setsid nohup .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 > /tmp/uv.log 2>&1 &
sleep 6
echo "--- health ---"
curl -s -o /dev/null -w "http %{http_code}\n" http://127.0.0.1:8000/auth/me
echo "--- uv tail ---"
tail -4 /tmp/uv.log
