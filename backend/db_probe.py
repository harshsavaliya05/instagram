import psycopg

conn = psycopg.connect(dbname="insta_crm", user="postgres", password="REMOVED-SECRET",
                       host="localhost", port=5432)
cur = conn.cursor()

print("=== targets: last_check + activity ===")
cur.execute("""
    SELECT username, following, last_check, last_activity
    FROM targets ORDER BY username
""")
for u, fol, lc, la in cur.fetchall():
    print(f"{u:24s} following={fol:6} last_check={lc} | {(la or '')[:80]}")

print()
print("=== recent AppLog (rate limit / session issues) ===")
cur.execute("""
    SELECT created_at, tone, message FROM app_logs
    ORDER BY id DESC LIMIT 15
""")
for ca, tone, msg in cur.fetchall():
    print(f"{ca} [{tone}] {msg[:120]}")

print()
print("=== following_links rows per target ===")
cur.execute("""
    SELECT t.username, count(*) FROM following_links f
    JOIN targets t ON t.id = f.target_id GROUP BY t.username ORDER BY 2 DESC
""")
for u, n in cur.fetchall():
    print(f"{u:24s} {n}")
conn.close()
