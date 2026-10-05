#!/bin/bash
cd ~/insta-crm/backend || exit 99
exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --log-level warning
