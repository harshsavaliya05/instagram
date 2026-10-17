#!/usr/bin/env python3
"""Log following-baseline counts every 10 minutes until stopped."""
import time

import psycopg

while True:
    try:
        conn = psycopg.connect(dbname="insta_crm", user="postgres", password="REMOVED-SECRET", host="localhost", port="5432")
        cur = conn.cursor()
        cur.execute(
            """
            SELECT t.username, count(*)
            FROM following_links fl JOIN targets t ON t.id = fl.target_id
            GROUP BY t.username ORDER BY count(*) DESC
            """
        )
        counts = dict(cur.fetchall())
        conn.close()
        line = time.strftime("%Y-%m-%d %H:%M:%S") + " | " + " | ".join(
            f"{k}:{v}" for k, v in counts.items()
        )
        print(line, flush=True)
    except Exception as e:
        print(time.strftime("%H:%M:%S"), "ERR", e, flush=True)
    time.sleep(600)
