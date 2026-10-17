"""Sample the following-scroll digits every 20s (bounded run)."""
import json
import sys
import time
import urllib.request

SECS = int(sys.argv[1]) if len(sys.argv) > 1 else 120

req = urllib.request.Request(
    "http://127.0.0.1:8000/auth/login",
    data=json.dumps({"username": "harsh", "password": "REMOVED-SECRET"}).encode(),
    headers={"Content-Type": "application/json"},
)
tok = json.load(urllib.request.urlopen(req))["access_token"]
hdr = {"Authorization": "Bearer " + tok}

start = time.time()
while time.time() - start < SECS:
    try:
        r = urllib.request.Request("http://127.0.0.1:8000/schedule/status", headers=hdr)
        c = json.load(urllib.request.urlopen(r)).get("cycle") or {}
        fp = c.get("following_progress") or {}
        ph = (c.get("phases") or {}).get("Monitor 01") or "-"
        det = (c.get("phase_detail") or {}).get("Monitor 01") or "-"
        print(
            time.strftime("%H:%M:%S"),
            ph, "|", det,
            "| stalled:", fp.get("stalled"),
            "| hb:", c.get("heartbeat_age_sec"),
            flush=True,
        )
    except Exception as exc:  # noqa: BLE001
        print(time.strftime("%H:%M:%S"), "status error:", exc, flush=True)
    time.sleep(20)
