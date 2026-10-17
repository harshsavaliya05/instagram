import glob
import os

import psycopg

print("=== session files ===")
for p in sorted(glob.glob("/home/harsh/insta-crm/backend/.sessions/*")):
    print(os.path.basename(p), os.path.getsize(p), "bytes")

print()
print("=== monitors ===")
cur = psycopg.connect(dbname="insta_crm", user="postgres", password="REMOVED-SECRET",
                      host="localhost", port=5432).cursor()
cur.execute("SELECT name, status, last_check FROM monitors ORDER BY name")
for r in cur.fetchall():
    print(r)

print()
print("=== app log (scraper) last 12 ===")
cur.execute("SELECT created_at, tone, message FROM logs ORDER BY id DESC LIMIT 12")
for ca, tone, msg in cur.fetchall():
    print(str(ca)[:19], f"[{tone}]", str(msg)[:110])
