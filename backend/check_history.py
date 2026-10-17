"""Verify History page events and avatar precisely."""
import asyncio

from playwright.async_api import async_playwright


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(viewport={"width": 1400, "height": 900})
        await page.goto("http://localhost:4173/login", timeout=30000)
        await page.fill("input[placeholder='user']", "harsh")
        await page.fill("input[placeholder='key']", "REMOVED-SECRET")
        await page.click("button.kv3-btn")
        await page.wait_for_timeout(2500)
        await page.goto("http://localhost:4173/history", timeout=30000)
        await page.wait_for_timeout(1500)
        await page.get_by_placeholder("Type a username, e.g. diamond_house_mumbai").fill("harsh.savaliya__")
        await page.wait_for_timeout(2500)
        body = await page.inner_text("body")
        print("events line:", [l for l in body.split("\n") if "events" in l.lower()][:3])
        print("No events shown:", "No events" in body)
        imgs = await page.eval_on_selector_all("img", "els => els.map(e => [e.src.split('/').pop(), e.naturalWidth])")
        print("history imgs:", imgs)
        await page.screenshot(path="/tmp/history_after.png")
        await browser.close()


asyncio.run(main())
