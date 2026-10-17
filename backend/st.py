import json
import time
import urllib.request

req = urllib.request.Request(
    "http://127.0.0.1:8000/auth/login",
    data=json.dumps({"username": "harsh", "password": "REMOVED-SECRET"}).encode(),
    headers={"Content-Type": "application/json"},
)
tok = json.load(urllib.request.urlopen(req))["access_token"]
r = urllib.request.Request(
    "http://127.0.0.1:8000/schedule/status",
    headers={"Authorization": "Bearer " + tok},
)
d = json.load(urllib.request.urlopen(r))

print("KEYS:", sorted(d.keys()))
c = d.get("cycle") or {}
print("cycle keys:", sorted(c.keys()))
ru = c.get("rest_until") or 0
print("cycle_active", c.get("cycle_active"), "| current", c.get("current_monitor"), c.get("current_target"))
print("phases", c.get("phases"), "| detail", c.get("phase_detail"))
print("rest left", round(ru - time.time()) if ru else 0, "s")
print("following_progress", c.get("following_progress"))
print("done", c.get("done"))
print("heartbeat_age", c.get("heartbeat_age_sec"))
print("last_result", d.get("last_result"), "| next_run_in", d.get("next_run_in_sec"))
