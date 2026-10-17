import psycopg

from app.scraper.checker import parse_count

cur = psycopg.connect(dbname="insta_crm", user="postgres", password="REMOVED-SECRET",
                      host="localhost", port=5432).cursor()
cur.execute("""
    SELECT t.username, t.status, t.following, t.followers, t.posts,
           (SELECT count(*) FROM following_links f WHERE f.target_id = t.id) AS links,
           t.last_check, left(coalesce(t.last_activity,''), 60)
    FROM targets t
    WHERE t.username IN ('diamond.dealer','iamthediamondguy')
    ORDER BY t.username
""")
for r in cur.fetchall():
    u, st, fing, fol, posts, links, lc, act = r
    print(f"{u:18} status={st:8} following={str(fing):8} parsed={parse_count(fing or ''):6} "
          f"links={links:5} last_check={lc}")
    print(f"   activity: {act}")
