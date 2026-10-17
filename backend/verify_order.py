"""Plan check: the big first-baseline account must run LAST in its round."""
import asyncio

from app.scraper import scheduler as S
from app.scraper import worker

mons, _ = worker._db_snapshot()
long_last = {m["name"]: list(m.get("long", [])) for m in mons}
print("pinned-last =", long_last)

sched = S.load_schedule({"gap_min": "3", "gap_max": "7"})


async def fake_check(m, t):
    return m + ": " + t + " ok"


async def main():
    for m in mons:
        res = await S.run_monitor_cycle(
            m["name"], m["targets"], sched, 60,
            sleep_fn=lambda s: asyncio.sleep(0), check_fn=fake_check,
            pin_last=long_last.get(m["name"], []))
        names = [r.split(": ")[1] for r in res if ": " in r]
        print(m["name"], "->", names)


asyncio.run(main())
