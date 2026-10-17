#!/usr/bin/env bash
BASE=http://127.0.0.1:8000
TOKEN=$(curl -s -X POST "$BASE/auth/login" -H 'Content-Type: application/json' \
  -d '{"username":"harsh","password":"REMOVED-SECRET"}' \
  | python3 -c 'import json,sys;print(json.load(sys.stdin).get("access_token",""))')
curl -s "$BASE/schedule/status" -H "Authorization: Bearer $TOKEN" | python3 -c '
import json,sys,time
d=json.load(sys.stdin); c=d.get("cycle",{}) or {}
print("cycle_active:", d.get("cycle_active"), "| elapsed_min:", round((time.time()-c.get("started_at",0))/60,1))
print("phases:", c.get("phases"), "| detail:", c.get("phase_detail"))
rest = c.get("rest_until") or 0
print("resting:", rest > time.time(), "| seconds left:", max(0, int(rest-time.time())))
print("done:", c.get("done"))
'
