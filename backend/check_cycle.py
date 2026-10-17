"""Screenshot the Cycle page to verify the following-progress readout."""
import asyncio

from playwright.async_api import async_playwright


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch()
        page = await b.new_page(viewport={"width": 1500, "height": 950})
        await page.goto("http://localhost:3000/login", timeout=30000)
        await page.fill("input[placeholder='user']", "harsh")
        await page.fill("input[placeholder='key']", "REMOVED-SECRET")
        await page.click("button.kv3-btn")
        await page.wait_for_timeout(2500)
        await page.goto("http://localhost:3000/cycle", timeout=30000)
        await page.wait_for_timeout(4000)
        await page.screenshot(path="/tmp/cycle_progress.png")
        print("done")
        await b.close()


asyncio.run(main())
