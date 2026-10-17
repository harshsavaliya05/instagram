import psycopg

conn = psycopg.connect(dbname="insta_crm", user="postgres", password="REMOVED-SECRET",
                       host="localhost", port=5432)
cur = conn.cursor()

print("=== logs table: last 20 ===")
cur.execute("SELECT * FROM logs ORDER BY id DESC LIMIT 20")
cols = [c.name for c in cur.description]
rows = cur.fetchall()
for r in rows:
    d = dict(zip(cols, r))
    ts = d.get("created_at") or d.get("at") or ""
    print(f"{str(ts)[:19]} [{d.get('tone','')}] {str(d.get('message',''))[:140]}")

print()
print("=== scrap/backoff-ish settings ===")
cur.execute("SELECT key, value FROM settings ORDER BY key")
for k, v in cur.fetchall():
    print(f"{k} = {v}")

print()
print("=== profile_checks: today per target ===")
cur.execute("""
    SELECT t.username, count(*), max(p.checked_at)
    FROM profile_checks p JOIN targets t ON t.id = p.target_id
    WHERE p.checked_at > now() - interval '1 day'
    GROUP BY t.username ORDER BY 3 DESC
""")
for u, n, mx in cur.fetchall():
    print(f"{u:24s} checks={n:3} latest={mx}")
conn.close()
