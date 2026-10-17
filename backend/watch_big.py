"""Live watcher: what each monitor is doing + the big accounts' baseline size."""
import json
import time
import urllib.request

import psycopg

BASE = "http://127.0.0.1:8000"
TOKEN = ""


def login():
    global TOKEN
    req = urllib.request.Request(
        BASE + "/auth/login",
        data=json.dumps({"username": "harsh", "password": "REMOVED-SECRET"}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        TOKEN = json.load(r).get("access_token", "")


def status():
    req = urllib.request.Request(BASE + "/schedule/status",
                                 headers={"Authorization": "Bearer " + TOKEN})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)


def links():
    cur = psycopg.connect(dbname="insta_crm", user="postgres", password="REMOVED-SECRET",
                          host="localhost", port=5432).cursor()
    cur.execute("""
        SELECT t.username, count(f.id)
        FROM targets t LEFT JOIN following_links f ON f.target_id = t.id
        WHERE t.username IN ('diamond.dealer','iamthediamondguy')
        GROUP BY t.username ORDER BY t.username
    """)
    return {u: n for u, n in cur.fetchall()}


login()
for i in range(300):
    try:
        s = status()
        c = s.get("cycle") or {}
        phases = c.get("phases") or {}
        detail = c.get("phase_detail") or {}
        parts = [f"{mm} [{phases[mm]}] {detail.get(mm, '')}" for mm in sorted(phases)]
        rest = c.get("rest_until") or 0
        left = max(0, int(rest - time.time())) if rest else 0
        print(f"{time.strftime('%H:%M:%S')} active={s.get('cycle_active')} "
              f"done={len(c.get('done') or [])} rest={left}s | " + " | ".join(parts),
              flush=True)
        if i % 6 == 0:
            print("        links:", links(), flush=True)
    except Exception as exc:
        print(f"{time.strftime('%H:%M:%S')} watcher error: {type(exc).__name__}", flush=True)
        try:
            login()
        except Exception:
            pass
    time.sleep(15)
