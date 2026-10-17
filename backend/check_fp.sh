#!/usr/bin/env bash
BASE=http://127.0.0.1:8000
TOKEN=$(curl -s -X POST "$BASE/auth/login" -H 'Content-Type: application/json' \
  -d '{"username":"harsh","password":"REMOVED-SECRET"}' \
  | python3 -c 'import json,sys;print(json.load(sys.stdin).get("access_token",""))')
curl -s "$BASE/schedule/status" -H "Authorization: Bearer $TOKEN" | python3 -m json.tool > /tmp/pped.png_status.json
grep -nE 'phase|following_progress|current_target|current_monitor' /tmp/pped.png_status.json | head -12
