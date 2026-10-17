#!/usr/bin/env bash
# Poll /schedule/status for ~30 min; log phase + live digits per monitor.
BASE=http://127.0.0.1:8000
TOKEN=$(curl -s -X POST "$BASE/auth/login" -H 'Content-Type: application/json' \
  -d '{"username":"harsh","password":"REMOVED-SECRET"}' \
  | python3 -c 'import json,sys;print(json.load(sys.stdin).get("access_token",""))')
: > /tmp/fp_watch.log
for i in $(seq 1 60); do
  curl -s "$BASE/schedule/status" -H "Authorization: Bearer $TOKEN" | python3 -c '
import json,sys,time
d = json.load(sys.stdin)
c = d.get("cycle", {}) or {}
ph = c.get("phases") or {}
dt = c.get("phase_detail") or {}
bo = c.get("backoffs") or {}
fp = c.get("following_progress") or {}
bits = []
for m in sorted(set(list(ph.keys()) + list(bo.keys()))):
    p = ph.get(m, "-")
    if m in bo:
        p += " %dm-left" % max(1, int(bo[m]) // 60)
    det = dt.get(m, "")
    bits.append("%s:%s%s" % (m, p, (" [" + det + "]") if det else ""))
line = " | ".join(bits) if bits else "-"
if fp:
    line += " DIGITS=%s/%s" % (fp.get("fetched"), fp.get("expected"))
print(time.strftime("%H:%M:%S"), line)
' >> /tmp/fp_watch.log
  sleep 30
done
