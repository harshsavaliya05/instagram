"""Full smoke test of the live demo site: login + all pages + screenshot."""
import asyncio

from playwright.async_api import async_playwright

ROUTES = ["/", "/activity", "/watchlist", "/sessions", "/history", "/cycle", "/team", "/settings"]
BASE = "https://insta-crm.pages.dev"


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(viewport={"width": 1400, "height": 900})
        errors, fails = [], []
        page.on("pageerror", lambda e: errors.append(f"{page.url}: {e}"))
        page.on("response", lambda r: fails.append(f"{r.status} {r.url}") if r.status >= 400 else None)

        await page.goto(f"{BASE}/login", timeout=45000)
        await page.wait_for_timeout(2500)
        await page.fill("input[placeholder='user']", "harsh")
        await page.fill("input[placeholder='key']", "REMOVED-SECRET")
        await page.click("button.kv3-btn")
        await page.wait_for_timeout(6000)
        print("URL after login:", page.url)
        await page.screenshot(path="/tmp/live_home.png")

        for route in ROUTES:
            await page.goto(f"{BASE}{route}", timeout=45000)
            await page.wait_for_timeout(2500)

        for r in ROUTES:
            n = sum(1 for e in errors if r in e)
            print(("FAIL " if n else "OK   ") + (r or "/(home)"))
        print("--- http >=400:", *[f for f in fails if "_redirects" not in f][:8], sep="\n")
        print("--- pageerrors:", *errors[:6], sep="\n")
        await browser.close()


asyncio.run(main())
