#!/usr/bin/env bash
# Inspect scheduler + session state using the local API.
BASE=http://127.0.0.1:8000
TOKEN=$(curl -s -X POST "$BASE/auth/login" -H 'Content-Type: application/json' \
  -d '{"username":"harsh","password":"REMOVED-SECRET"}' \
  | python3 -c 'import json,sys;print(json.load(sys.stdin).get("access_token",""))')
if [ -z "$TOKEN" ]; then echo "login failed"; exit 1; fi
echo "== schedule/status =="
curl -s "$BASE/schedule/status" -H "Authorization: Bearer $TOKEN"
echo; echo "== sessions =="
curl -s "$BASE/sessions" -H "Authorization: Bearer $TOKEN" \
  | python3 -m json.tool 2>/dev/null | head -60
