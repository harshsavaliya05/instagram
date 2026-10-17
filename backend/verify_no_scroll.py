"""Will the next cycle scroll again? Show the real numbers behind the gate."""
import psycopg

from app.scraper.checker import _baseline_acceptable

cur = psycopg.connect(dbname="insta_crm", user="postgres", password="REMOVED-SECRET",
                      host="localhost", port=5432).cursor()
cur.execute("""
    SELECT t.username, t.following,
           count(f.id) FILTER (WHERE f.removed = false) AS active,
           count(f.id) AS total
    FROM targets t LEFT JOIN following_links f ON f.target_id = t.id
    WHERE t.username IN ('diamond.dealer','iamthediamondguy')
    GROUP BY t.username, t.following ORDER BY t.username
""")
for user, following, active, total in cur.fetchall():
    expected = int("".join(c for c in str(following) if c.isdigit()) or 0)
    ok = _baseline_acceptable(int(active), expected)
    print(f"{user}: page count={expected} stored={active} (total rows {total})")
    print(f"   accepted as complete? {ok}  -> next cycle scrolls? "
          f"{'NO' if ok else 'YES'}")
