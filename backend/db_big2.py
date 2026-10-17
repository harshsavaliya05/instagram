import psycopg

cur = psycopg.connect(dbname="insta_crm", user="postgres", password="REMOVED-SECRET",
                      host="localhost", port=5432).cursor()
cur.execute("""
    SELECT username, last_check, last_activity
    FROM targets WHERE username IN ('diamond.dealer', 'iamthediamondguy')
""")
for r in cur.fetchall():
    print(r)
