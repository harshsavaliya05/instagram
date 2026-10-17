#!/usr/bin/env bash
# Poll /schedule/status for up to ~25 min; log every phase / backoff / digit change.
BASE=http://127.0.0.1:8000
TOKEN=$(curl -s -X POST "$BASE/auth/login" -H 'Content-Type: application/json' \
  -d '{"username":"harsh","password":"REMOVED-SECRET"}' \
  | python3 -c 'import json,sys;print(json.load(sys.stdin).get("access_token",""))')
: > /tmp/fp_watch.log
for i in $(seq 1 50); do
  curl -s "$BASE/schedule/status" -H "Authorization: Bearer $TOKEN" | python3 -c '
import json,sys,time
d = json.load(sys.stdin)
c = d.get("cycle", {}) or {}
fp = c.get("following_progress") or {}
ph = c.get("phases") or {}
bo = c.get("backoffs") or {}
bits = []
for m in sorted(set(list(ph.keys()) + list(bo.keys()))):
    p = ph.get(m, "-")
    if m in bo:
        p += " (%dm left)" % max(1, int(bo[m]) // 60)
    bits.append("%s: %s" % (m, p))
line = " | ".join(bits) if bits else "-"
if fp:
    line += "  DIGITS=%s/%s" % (fp.get("fetched"), fp.get("expected"))
print(time.strftime("%H:%M:%S"), line)
' >> /tmp/fp_watch.log
  sleep 30
done
