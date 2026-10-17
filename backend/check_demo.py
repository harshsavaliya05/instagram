"""Open the deployed build locally, log in, and capture console + screenshot."""
import asyncio

from playwright.async_api import async_playwright


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(viewport={"width": 1400, "height": 900})
        console: list[str] = []
        page.on("console", lambda m: console.append(f"{m.type}: {m.text}"))
        page.on("pageerror", lambda e: console.append(f"PAGEERROR: {type(e).__name__}\n{getattr(e, 'stack', '')}"))
        fails: list[str] = []
        page.on("response", lambda r: fails.append(f"{r.status} {r.url}") if r.status >= 400 else None)

        await page.goto("http://localhost:4173/", timeout=30000)
        await page.wait_for_timeout(1500)
        if "login" not in page.url:
            await page.goto("http://localhost:4173/login", timeout=30000)
        await page.wait_for_timeout(1000)

        await page.fill("input[placeholder='user']", "harsh")
        await page.fill("input[placeholder='key']", "REMOVED-SECRET")
        await page.click("button.kv3-btn")
        await page.wait_for_timeout(4000)

        await page.screenshot(path="/tmp/demo_after_login.png", full_page=False)
        print("URL after login:", page.url)
        print("--- network >=400 ---")
        for f in fails:
            print(f)
        print("--- console (last 25) ---")
        for line in console[-25:]:
            print(line)
        await browser.close()


asyncio.run(main())
