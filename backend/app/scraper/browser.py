"""Stealth browser factory. One place for all fingerprint-hiding settings."""

import os
from pathlib import Path

from playwright.async_api import Browser, BrowserContext, Playwright
from playwright_stealth import Stealth

# SCRAPER_HEADLESS=0 runs a headed browser (needs display or xvfb-run).
# Headed is harder to fingerprint than headless-shell. Default stays
# headless for stability; flip it if Instagram starts challenging logins.
HEADLESS = os.environ.get("SCRAPER_HEADLESS", "1") != "0"

SESSIONS_DIR = Path(__file__).resolve().parent.parent.parent / ".sessions"
SESSIONS_DIR.mkdir(exist_ok=True)

# Real-looking desktop fingerprint. Rotated per monitor so all 10
# sessions don't look identical.
VIEWPORTS = [
    {"width": 1366, "height": 768},
    {"width": 1440, "height": 900},
    {"width": 1536, "height": 864},
    {"width": 1280, "height": 800},
]

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0.0.0 Safari/537.36"
)


def session_file(monitor_name: str) -> Path:
    safe = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in monitor_name.strip())
    return SESSIONS_DIR / f"{safe}.json"


def lock_down(path: Path) -> None:
    """Owner-only permissions for session cookies. Never world-readable."""
    try:
        path.chmod(0o600)
    except OSError:
        pass


async def new_context(
    pw: Playwright, monitor_name: str, headless: bool | None = None, fresh: bool = False
) -> tuple[Browser, BrowserContext]:
    """Launch stealth Chromium + persistent-login context for one monitor.

    fresh=True skips loading any saved cookies — used for logins so a
    stale/expired session can never leak into the login attempt.
    """
    if headless is None:
        headless = HEADLESS
    browser = await pw.chromium.launch(
        headless=headless,
        args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
    )
    idx = abs(hash(monitor_name)) % len(VIEWPORTS)
    vp = VIEWPORTS[idx]
    saved = session_file(monitor_name)
    ctx = await browser.new_context(
        user_agent=USER_AGENT,
        viewport=vp,  # type: ignore[arg-type]
        locale="en-US",
        timezone_id="Asia/Kolkata",
        storage_state=str(saved) if (not fresh and saved.exists()) else None,
    )
    await Stealth().apply_stealth_async(ctx)
    return browser, ctx
