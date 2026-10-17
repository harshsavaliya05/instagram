"""Visit every route in the demo build and report any page errors."""
import asyncio

from playwright.async_api import async_playwright

ROUTES = ["/", "/activity", "/watchlist", "/sessions", "/history", "/cycle", "/team", "/settings"]


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(viewport={"width": 1400, "height": 900})
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(f"{page.url.split('5188')[-1]}: {e}"))

        await page.goto("http://localhost:4173/login", timeout=30000)
        await page.fill("input[placeholder='user']", "harsh")
        await page.fill("input[placeholder='key']", "REMOVED-SECRET")
        await page.click("button.kv3-btn")
        await page.wait_for_timeout(3000)

        for route in ROUTES:
            await page.goto(f"http://localhost:4173{route}", timeout=30000)
            await page.wait_for_timeout(1200)

        for r in ROUTES:
            n = sum(1 for e in errors if r in e)
            print(("FAIL " if n else "OK   ") + (r or "/(home)"))
        if errors:
            print("\n".join(errors[:10]))
        await browser.close()


asyncio.run(main())
