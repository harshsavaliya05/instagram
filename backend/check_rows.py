"""Dump first rows of the Activity grid to verify sort order."""
import asyncio

from playwright.async_api import async_playwright


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch()
        page = await b.new_page(viewport={"width": 1600, "height": 950})
        await page.goto("http://localhost:4173/login", timeout=30000)
        await page.fill("input[placeholder='user']", "harsh")
        await page.fill("input[placeholder='key']", "REMOVED-SECRET")
        await page.click("button.kv3-btn")
        await page.wait_for_timeout(2500)
        await page.goto("http://localhost:4173/activity", timeout=30000)
        await page.wait_for_timeout(3500)
        txt = await page.inner_text("body")
        lines = [l for l in txt.split("\n") if l.strip()][:60]
        for l in lines:
            print(l)
        await page.screenshot(path="/tmp/activity_sorted.png")
        await b.close()


asyncio.run(main())
