"""Verify Activity page: newest first, no Manual scrape rows."""
import asyncio

from playwright.async_api import async_playwright


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(viewport={"width": 1600, "height": 950})
        await page.goto("http://localhost:4173/login", timeout=30000)
        await page.fill("input[placeholder='user']", "harsh")
        await page.fill("input[placeholder='key']", "REMOVED-SECRET")
        await page.click("button.kv3-btn")
        await page.wait_for_timeout(2500)
        await page.goto("http://localhost:4173/activity", timeout=30000)
        await page.wait_for_timeout(3000)
        body = await page.inner_text("body")
        print("Manual scrape rows visible:", "Manual scrape" in body)
        # first 12 date cells in the grid (ag-grid row order)
        cols = await page.eval_on_selector_all(
            ".ag-center-cols-container .ag-row",
            "els => els.slice(0, 8).map(r => r.innerText.split('\\n').slice(-2).join(' | '))",
        )
        print("first rows (date | detected):")
        for c in cols:
            print("  ", c)
        await page.screenshot(path="/tmp/activity_sorted.png")
        await browser.close()


asyncio.run(main())
