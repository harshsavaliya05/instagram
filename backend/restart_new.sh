#!/bin/bash
pgrep -f "Xvfb :99" >/dev/null || (setsid nohup Xvfb :99 -screen 0 1280x800x24 >/tmp/xvfb.log 2>&1 < /dev/null &)
sleep 1
pkill -f "uvicorn app.main:app" || true
sleep 3
cd ~/insta-crm/backend && exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --log-level warning
