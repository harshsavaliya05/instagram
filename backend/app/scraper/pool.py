"""Monitor login pool. One shared headless browser, one light context
per monitor (max 10). Each monitor keeps its own storage_state JSON.

- Passwords are NEVER stored. Login once via login_cli.py; only cookies
  stay on disk in backend/.sessions/ with 600 permissions.
- Pool reuses contexts; checker acquires per monitor-cycle and releases
  at the end. A semaphore caps concurrent page work at 4.
"""

from __future__ import annotations

import asyncio

from playwright.async_api import Browser, BrowserContext, Playwright, async_playwright

from .browser import HEADLESS, USER_AGENT, VIEWPORTS, session_file

MAX_POOL = 10

_pw: Playwright | None = None
_browser: Browser | None = None
_slots: dict[str, BrowserContext] = {}
_mtime: dict[str, float] = {}
_lock = asyncio.Lock()

# Caps concurrent browser operations (ban-safety + RAM-safety).
work_slot = asyncio.Semaphore(4)


async def _shared_browser(headless: bool | None = None) -> Browser:
    global _pw, _browser
    # Dead browser (crash/OOM)? Drop it (and its driver) so fresh ones launch.
    if _browser is not None and not _browser.is_connected():
        _browser = None
        if _pw is not None:
            try:
                await _pw.stop()
            except Exception:
                pass
            _pw = None
    if _browser is not None:
        return _browser
    if headless is None:
        headless = HEADLESS
    _pw = await async_playwright().start()
    _browser = await _pw.chromium.launch(
        headless=headless,
        args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
    )
    return _browser


async def acquire(monitor_name: str, headless: bool | None = None) -> BrowserContext:
    from playwright_stealth import Stealth

    async with _lock:
        sf = session_file(monitor_name)
        disk_mtime = sf.stat().st_mtime if sf.exists() else 0.0
        old = _slots.pop(monitor_name, None)
        if old is not None:
            # Fresh login while server runs? Drop the stale context.
            if _mtime.get(monitor_name, 0.0) >= disk_mtime:
                _slots[monitor_name] = old
                return old
            try:
                await old.close()
            except Exception:
                pass
        if len(_slots) >= MAX_POOL:
            raise RuntimeError(f"Pool full ({MAX_POOL}). Release a monitor first.")
        browser = await _shared_browser(headless)
        idx = abs(hash(monitor_name)) % len(VIEWPORTS)
        vp = VIEWPORTS[idx]
        ctx = await browser.new_context(
            user_agent=USER_AGENT,
            viewport=vp,  # type: ignore[arg-type]
            locale="en-US",
            timezone_id="Asia/Kolkata",
            storage_state=str(sf) if sf.exists() else None,
        )
        await Stealth().apply_stealth_async(ctx)
        _slots[monitor_name] = ctx
        _mtime[monitor_name] = disk_mtime
        return ctx


async def release(monitor_name: str) -> None:
    async with _lock:
        ctx = _slots.pop(monitor_name, None)
        _mtime.pop(monitor_name, None)
    if ctx is not None:
        try:
            await ctx.close()
        except Exception:
            pass


async def release_all() -> None:
    global _pw, _browser
    async with _lock:
        names = list(_slots.keys())
        ctxs = [_slots.pop(n) for n in names]
        _mtime.clear()
        browser, pw = _browser, _pw
        _browser, _pw = None, None
    for ctx in ctxs:
        try:
            await ctx.close()
        except Exception:
            pass
    if browser is not None:
        try:
            await browser.close()
        except Exception:
            pass
    if pw is not None:
        try:
            await pw.stop()
        except Exception:
            pass


def active() -> list[str]:
    return sorted(_slots.keys())


class _CompatPool:
    """Keeps `pool.acquire/release/...` call sites working."""

    async def acquire(self, monitor_name: str, headless: bool | None = None) -> BrowserContext:
        return await acquire(monitor_name, headless if headless is not None else HEADLESS)

    async def release(self, monitor_name: str) -> None:
        return await release(monitor_name)

    async def release_all(self) -> None:
        return await release_all()

    def active(self) -> list[str]:
        return active()


pool = _CompatPool()
