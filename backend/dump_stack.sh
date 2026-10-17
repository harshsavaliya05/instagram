#!/usr/bin/env bash
PID=$(pgrep -f "uvicorn app.main" | head -1)
echo "uvicorn pid: $PID"
echo "--- api log ---"
ls -la /tmp/ig_api.log 2>/dev/null || echo "no ig_api.log"
echo "--- stack dump (where is it stuck) ---"
cd /home/harsh/insta-crm/backend
.venv/bin/py-spy dump --pid "$PID" 2>&1 | head -70
