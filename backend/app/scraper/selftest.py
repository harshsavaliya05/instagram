"""Step-1 self test: stealth browser launches, webdriver hidden, pool works.
No Instagram hit (ban-safe). Run: .venv/bin/python -m app.scraper.selftest
"""

import asyncio

from playwright.async_api import async_playwright

from .browser import new_context
from .pool import pool


async def main() -> None:
    async with async_playwright() as pw:
        browser, ctx = await new_context(pw, "SelfTest-Monitor", headless=True)
        page = await ctx.new_page()
        await page.goto("about:blank")
        webdriver = await page.evaluate("navigator.webdriver")
        ua = await page.evaluate("navigator.userAgent")
        print(f"webdriver flag: {webdriver} (must be None/False)")
        print(f"user agent: {ua[:60]}...")
        assert webdriver in (None, False), "Stealth failed: webdriver visible!"
        await browser.close()

    # pool acquire/release without network
    ctx2 = await pool.acquire("SelfTest-Monitor", headless=True)
    assert "SelfTest-Monitor" in pool.active()
    await pool.release("SelfTest-Monitor")
    assert pool.active() == []
    print("POOL OK: acquire + release works")
    print("SELFTEST PASSED")


if __name__ == "__main__":
    asyncio.run(main())
