"""End-to-end proof that the human scroll path harvests a big following list.

Run with the scheduler PAUSED (no parallel session from the same IP). Phases
and per-scroll digits are printed live so the timing is visible; the DB is
read afterwards to prove the list was stored.
"""
import asyncio
import time

import psycopg

from app.scraper import checker

T0 = time.time()


def _ts() -> str:
    return f"[{time.time() - T0:6.1f}s]"


_orig_phase = checker._set_phase
_orig_detail = checker._set_detail


def _phase(mm, name):
    print(_ts(), mm, "PHASE:", name, flush=True)
    return _orig_phase(mm, name)


def _detail(mm, txt):
    print(_ts(), mm, "   ·", txt, flush=True)
    return _orig_detail(mm, txt)


checker._set_phase = _phase
checker._set_detail = _detail


def _db(u: str) -> None:
    cur = psycopg.connect(dbname="insta_crm", user="postgres", password="REMOVED-SECRET",
                          host="localhost", port=5432).cursor()
    cur.execute("SELECT id FROM targets WHERE username = %s", (u,))
    row = cur.fetchone()
    if not row:
        print(f"   DB: {u} not found")
        return
    tid = row[0]
    cur.execute("SELECT count(*) FROM following_links WHERE target_id = %s", (tid,))
    links = cur.fetchone()[0]
    cur.execute("SELECT count(*) FROM following_links WHERE target_id = %s AND removed = false", (tid,))
    active = cur.fetchone()[0]
    cur.execute("SELECT last_activity, last_check FROM targets WHERE id = %s", (tid,))
    act, lc = cur.fetchone()
    print(f"   DB: links={links} active={active} last_check={lc}")
    print(f"   DB: activity={str(act)[:150]}")


async def one(monitor: str, u: str) -> None:
    print(f"\n===== {monitor} -> {u} =====", flush=True)
    res = await checker.check_one(monitor, u)
    print(f"   RESULT: {res}", flush=True)
    _db(u)


async def main() -> None:
    await one("Monitor 01", "diamond.dealer")
    await one("Monitor 02", "iamthediamondguy")
    print(f"\nTOTAL {time.time() - T0:.0f}s", flush=True)


asyncio.run(main())
