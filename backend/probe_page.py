"""What does Instagram actually serve for the profile page right now?"""
import asyncio

from app.scraper.pool import acquire, release


async def main() -> None:
    ctx = await acquire("Monitor 01")
    page = await ctx.new_page()
    try:
        resp = await page.goto("https://www.instagram.com/diamond.dealer/",
                               wait_until="domcontentloaded", timeout=30000)
        print("HTTP status:", resp.status if resp else None)
        await asyncio.sleep(5)
        body = await page.evaluate("() => (document.body.innerText || '')")
        print("--- body (700 chars) ---")
        print(" ".join((body or "").split())[:700])
        print("--- url ---", page.url)
        print("--- title ---", await page.title())
    finally:
        try:
            await page.close()
        except Exception:
            pass
        await release("Monitor 01")


asyncio.run(main())
