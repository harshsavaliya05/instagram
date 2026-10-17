#!/usr/bin/env bash
# Print the live per-monitor phase + digits a few times so we can watch it move.
BASE=http://127.0.0.1:8000
TOKEN=$(curl -s -X POST "$BASE/auth/login" -H 'Content-Type: application/json' \
  -d '{"username":"harsh","password":"REMOVED-SECRET"}' \
  | python3 -c 'import json,sys;print(json.load(sys.stdin).get("access_token",""))')
for i in $(seq 1 12); do
  curl -s "$BASE/schedule/status" -H "Authorization: Bearer $TOKEN" | python3 -c '
import json,sys,time
d=json.load(sys.stdin); c=d.get("cycle",{}) or {}
ph=c.get("phases") or {}; dt=c.get("phase_detail") or {}; bo=c.get("backoffs") or {}
now=time.time()
out=[]
for m in sorted(set(list(ph)+list(bo))):
    since=c.get("phase_since",{}).get(m,0)
    out.append("%s %s %ds [%s]" % (m, ph.get(m,"-"), int(now-since) if since else 0, dt.get(m,"")))
print(time.strftime("%H:%M:%S"), "||", " | ".join(out) or "no active target")
'
  sleep 20
done
