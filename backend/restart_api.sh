#!/bin/bash
# LOG_LEVEL=warning silences the opencode.exe port-8000 probe noise
# (it polls /health + /v1/models every ~30s; harmless, info-level only).
pkill -f "uvicorn app.main:app" || true
sleep 3
cd ~/insta-crm/backend && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --log-level ${LOG_LEVEL:-warning}
