#!/usr/bin/env bash
PID=$(pgrep -f "uvicorn app.main" | head -1)
echo "pid=$PID"
ps -o pid,lstart,etime,cmd -p "$PID"
echo "--- mtimes ---"
ls -la --time-style=+%H:%M:%S /home/harsh/insta-crm/backend/app/scraper/worker.py
ls -la --time-style=+%H:%M:%S /home/harsh/insta-crm/backend/app/scraper/ig_client.py
ls -la --time-style=+%H:%M:%S /tmp/uv.log
echo "--- log files ---"
ls -la /tmp/ig_api.log /tmp/stall.log 2>/dev/null || echo "(ig_api/stall log not created)"
echo "--- phase now ---"
bash /home/harsh/insta-crm/backend/check_rest.sh
