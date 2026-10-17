#!/usr/bin/env bash
# Unpause the scheduler and show status.
BASE=http://127.0.0.1:8000
TOKEN=$(curl -s -X POST "$BASE/auth/login" -H 'Content-Type: application/json' \
  -d '{"username":"harsh","password":"REMOVED-SECRET"}' \
  | python3 -c 'import json,sys;print(json.load(sys.stdin).get("access_token",""))')
[ -z "$TOKEN" ] && { echo "login failed"; exit 1; }
if [ "$1" = "toggle" ]; then
  echo "== toggle =="
  curl -s -X POST "$BASE/schedule/toggle" -H "Authorization: Bearer $TOKEN"
  echo
fi
echo "== status =="
curl -s "$BASE/schedule/status" -H "Authorization: Bearer $TOKEN" | python3 -m json.tool | head -25
