"""Verify Activity page actually shows rows in the demo."""
import asyncio

from playwright.async_api import async_playwright


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(viewport={"width": 1400, "height": 900})
        await page.goto("http://localhost:5188/login", timeout=30000)
        await page.fill("input[placeholder='user']", "harsh")
        await page.fill("input[placeholder='key']", "REMOVED-SECRET")
        await page.click("button.kv3-btn")
        await page.wait_for_timeout(2500)
        await page.goto("http://localhost:5188/activity", timeout=30000)
        await page.wait_for_timeout(2500)
        body = await page.inner_text("body")
        print("NoRows:", "No rows" in body or "No Rows" in body)
        print("Row counts visible:", body.count("New post") > 0, body.count("iamsuratcitynews") > 0)
        await page.screenshot(path="/tmp/activity.png")
        await browser.close()


asyncio.run(main())
