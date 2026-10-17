"""Direct fallback run with live scroll digits + timing (real proof)."""
import asyncio
import time

from app.scraper import checker
from app.scraper.pool import acquire, release

T0 = time.time()


def _detail(mm, txt):
    if "scrolling" in (txt or "") or "following list" in (txt or ""):
        print(f"[{time.time() - T0:6.1f}s] {txt}", flush=True)
    return checker.__dict__["_orig_detail"](mm, txt)


_orig_detail = checker._set_detail
checker._set_detail = _detail


async def main() -> None:
    ctx = await acquire("Monitor 01")
    try:
        fb = await checker._page_fallback(
            ctx, "diamond.dealer",
            stored_following=2004, has_baseline=False, stored_posts=0,
            anchor_codes=[], beat=None, monitor_name="Monitor 01",
        )
        if fb is None:
            print(f"[{time.time() - T0:6.1f}s] RESULT: None (see /tmp/fb_err.log)")
            return
        lst = fb.get("following_list") or []
        print(f"[{time.time() - T0:6.1f}s] RESULT: {len(lst)} usernames "
              f"(expected {fb.get('exact_following')} / meta {fb.get('following')})")
        print("first 5:", lst[:5])
    finally:
        await release("Monitor 01")


asyncio.run(main())
