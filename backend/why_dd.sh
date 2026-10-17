#!/usr/bin/env bash
echo "=== fb_err.log (last 60) ==="
tail -60 /tmp/fb_err.log 2>/dev/null || echo "(empty)"
echo
echo "=== AppLog tail ==="
cd /home/harsh/insta-crm/backend || exit 1
.venv/bin/python - <<'PY'
import psycopg
cur = psycopg.connect(dbname='insta_crm', user='postgres', password='REMOVED-SECRET',
                      host='localhost', port=5432).cursor()
cur.execute("SELECT created_at, tone, message FROM logs ORDER BY id DESC LIMIT 10")
for ca, tone, msg in cur.fetchall():
    print(str(ca)[:19], f"[{tone}]", str(msg)[:120])
print()
cur.execute("""SELECT t.username, t.last_check, left(coalesce(t.last_activity,''),90)
               FROM targets t WHERE t.username IN
               ('diamond.dealer','iamthediamondguy','zendiamondindia','harsh.savaliya__','kisnadiamondjewellery')
               ORDER BY t.username""")
for r in cur.fetchall():
    print(r)
PY
