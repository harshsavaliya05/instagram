"""Does the improved scroll keep Instagram loading past the first batches?"""
import asyncio

from app.scraper import checker
from app.scraper.human import roll_bools, roll_fracs, roll_seq
from app.scraper.pool import acquire, release

URL = "https://www.instagram.com/diamond.dealer/"


async def main() -> None:
    ctx = await acquire("Monitor 01")
    page = await ctx.new_page()
    try:
        await page.goto(URL, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(6)
        await page.evaluate("""() => {
            const top = (a) => { const r = a.getBoundingClientRect(); return r.top >= 0 && r.top < 460 && r.width > 0; };
            let f = Array.from(document.querySelectorAll('header a[href*="/following"]')).find(top);
            if (!f) f = Array.from(document.querySelectorAll('header a, header button'))
                .find(a => (a.innerText || '').toLowerCase().includes('following') && top(a));
            if (f) f.click();
            return !!f;
        }""")
        await page.wait_for_selector('div[role="dialog"]', timeout=15000)
        await asyncio.sleep(4)

        pauses = roll_seq("dlg-pause", 4.0, 9.0, 600, min_sep=1.0)
        fracs = roll_fracs("dlg-landing", 600)
        blocks = roll_bools("dlg-reread", 600)  # placeholder shape
        ups = roll_bools("dlg-reread", 600)
        args = {"pauses": pauses, "fracs": fracs, "blocks": blocks, "ups": ups,
                "off": 0, "rounds": 5}
        for chunk in range(6):
            args["off"] = chunk * 5
            res = await page.evaluate(checker._DLG_SCROLL_JS, args)
            if not isinstance(res, dict) or not res.get("ok"):
                print(f"chunk {chunk}: dialog gone / not ok: {res}")
                break
            seen = res.get("seen") or []
            grow = res.get("grow") or []
            tail = grow[-1] if grow else []
            print(f"chunk {chunk}: collected={len(seen)} last={tail}")
            await asyncio.sleep(2)
        print("FINAL collected:", len(res.get("seen") or []))
    finally:
        try:
            await page.close()
        except Exception:
            pass
        await release("Monitor 01")


asyncio.run(main())
