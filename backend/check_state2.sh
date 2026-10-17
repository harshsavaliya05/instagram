#!/usr/bin/env bash
BASE=http://127.0.0.1:8000
TOKEN=$(curl -s -X POST "$BASE/auth/login" -H 'Content-Type: application/json' \
  -d '{"username":"harsh","password":"REMOVED-SECRET"}' \
  | python3 -c 'import json,sys;print(json.load(sys.stdin).get("access_token",""))')
curl -s "$BASE/schedule/status" -H "Authorization: Bearer $TOKEN" | python3 -c '
import json,sys
d = json.load(sys.stdin)
c = d.get("cycle", {})
print("cycle_active:", d.get("cycle_active"), "| elapsed_min:", round((__import__("time").time()-c.get("started_at",0))/60,1))
print("Monitor01 now:", c.get("current_map", {}).get("Monitor 01", "-"))
print("Monitor02 now:", c.get("current_map", {}).get("Monitor 02", "-"))
print("target:", c.get("current_target"), "| phase:", c.get("phase"), "| progress:", c.get("following_progress"))
print("done:", c.get("done"))
print("heartbeat_age_sec:", c.get("heartbeat_age_sec"), "stalled:", c.get("stalled"))
'
echo "== DB =="
cd /home/harsh/insta-crm/backend && .venv/bin/python db_snapshot.py | tail -10
