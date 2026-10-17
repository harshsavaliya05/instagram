"""Why did Monitor 01's target not store anything? Monitors + last results."""
import json
import urllib.request

import psycopg

BASE = "http://127.0.0.1:8000"
req = urllib.request.Request(BASE + "/auth/login",
    data=json.dumps({"username": "harsh", "password": "REMOVED-SECRET"}).encode(),
    headers={"Content-Type": "application/json"})
tok = json.load(urllib.request.urlopen(req, timeout=10)).get("access_token", "")
req = urllib.request.Request(BASE + "/schedule/status",
    headers={"Authorization": "Bearer " + tok})
d = json.load(urllib.request.urlopen(req, timeout=10))
c = d.get("cycle") or {}
print("last_cycle:", d.get("last_cycle"), "| last_result:", d.get("last_result"))
print("done:", c.get("done"))
print("plan:", c.get("plan"))
print("backoffs:", c.get("backoffs"))

cur = psycopg.connect(dbname="insta_crm", user="postgres", password="REMOVED-SECRET",
                      host="localhost", port=5432).cursor()
cur.execute("SELECT name, status, last_check FROM monitors ORDER BY name")
for r in cur.fetchall():
    print("monitor:", r)
