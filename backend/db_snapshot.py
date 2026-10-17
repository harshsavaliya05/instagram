import psycopg

conn = psycopg.connect(dbname="insta_crm", user="postgres", password="REMOVED-SECRET", host="localhost", port="5432")
cur = conn.cursor()
cur.execute("SELECT username, last_check, last_activity, following FROM targets WHERE username IN ('diamond.dealer','iamthediamondguy')")
for u, lc, la, fol in cur.fetchall():
    print("==", u, "| following:", fol, "| last_check:", lc)
    print("   last_activity:", (la or "")[:400])
conn.close()
