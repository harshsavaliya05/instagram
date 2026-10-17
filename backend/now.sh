#!/usr/bin/env bash
cd /home/harsh/insta-crm/backend || exit 1
.venv/bin/python - <<'PY'
import json, time, urllib.request

BASE = "http://127.0.0.1:8000"
req = urllib.request.Request(BASE + "/auth/login",
    data=json.dumps({"username": "harsh", "password": "REMOVED-SECRET"}).encode(),
    headers={"Content-Type": "application/json"})
tok = json.load(urllib.request.urlopen(req, timeout=10)).get("access_token", "")
req = urllib.request.Request(BASE + "/schedule/status",
    headers={"Authorization": "Bearer " + tok})
d = json.load(urllib.request.urlopen(req, timeout=10))
c = d.get("cycle") or {}
print("active:", d.get("cycle_active"), "| elapsed_min:",
      round((time.time() - (c.get("started_at") or 0)) / 60, 1))
print("current_monitor:", c.get("current_monitor"), "| current_target:", c.get("current_target"))
print("current_map:", c.get("current_map"))
ph = c.get("phases") or {}
pd = c.get("phase_detail") or {}
ps = c.get("phase_since") or {}
now = time.time()
for mm in sorted(ph):
    print(f"  {mm}: {ph[mm]} | {pd.get(mm,'')} | {int(now - ps.get(mm, now))}s")
print("following_progress:", c.get("following_progress"))
print("done:", c.get("done"))
print("plan:", (c.get("plan") or [])[:6])
PY
