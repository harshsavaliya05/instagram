#!/usr/bin/env bash
cd /home/harsh/insta-crm/backend || exit 1
.venv/bin/python - <<'PY'
import json, urllib.request

BASE = "http://127.0.0.1:8000"
req = urllib.request.Request(BASE + "/auth/login",
    data=json.dumps({"username": "harsh", "password": "REMOVED-SECRET"}).encode(),
    headers={"Content-Type": "application/json"})
tok = json.load(urllib.request.urlopen(req, timeout=10)).get("access_token", "")
req = urllib.request.Request(BASE + "/schedule/status",
    headers={"Authorization": "Bearer " + tok})
d = json.load(urllib.request.urlopen(req, timeout=10))
c = d.get("cycle") or {}
print("paused:", d.get("paused"), "running:", d.get("running"),
      "cycle_active:", d.get("cycle_active"), "mode:", d.get("mode"),
      "last_cycle:", d.get("last_cycle"))
print("phases:", c.get("phases"), "detail:", c.get("phase_detail"))
print("done:", (c.get("done") or [])[:8])
PY
