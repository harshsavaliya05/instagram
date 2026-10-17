"""Call the fallback directly and print the REAL exception (it is swallowed
inside the rate-limit handler, which is why every big account failed in 0.4s)."""
import asyncio
import traceback

from app.scraper import checker
from app.scraper.pool import acquire, release


async def main() -> None:
    ctx = await acquire("Monitor 01")
    try:
        fb = await checker._page_fallback(
            ctx, "diamond.dealer",
            stored_following=2004, has_baseline=False, stored_posts=0,
            anchor_codes=[], beat=None, monitor_name="Monitor 01",
        )
        print("OK fb:", None if fb is None else {k: v for k, v in fb.items() if k != "grid_posts"})
        if fb:
            print("following_list len:", len(fb.get("following_list") or []))
    except Exception:
        print("EXCEPTION:")
        traceback.print_exc()
    finally:
        await release("Monitor 01")


asyncio.run(main())
