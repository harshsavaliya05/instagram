"""Website-driven Instagram login (so the admin never touches a terminal).

One endpoint call opens a fresh stealth browser on the server, logs in
through Instagram's own web login gate, and saves ONLY cookies
(.sessions/<Monitor>.json, owner-only). The password lives in memory for
seconds and is never stored, logged, or returned.

Two-step SMS flow: if Instagram demands a 6-digit code, the browser is
parked (max 5 min) and the second call completes verification.
"""

from __future__ import annotations

import asyncio
import threading
import time

APP_ID = "936619743392459"  # Instagram web client id (public, in page source)
LOGIN_URL = "https://www.instagram.com/accounts/login/ajax/"
PENDING_TTL = 300  # parked 2FA browser lives at most 5 minutes

_lock = threading.Lock()
_thread: threading.Thread | None = None
_loop: asyncio.AbstractEventLoop | None = None
_pending: dict[str, dict] = {}


def _ensure_loop() -> asyncio.AbstractEventLoop:
    global _thread, _loop
    if _loop is not None:
        return _loop
    loop: asyncio.AbstractEventLoop = asyncio.new_event_loop()

    def _run() -> None:
        asyncio.set_event_loop(loop)
        loop.run_forever()

    _thread = threading.Thread(target=_run, daemon=True, name="weblogin")
    _thread.start()
    _loop = loop
    return loop


def _submit(coro, timeout: float = 150.0):
    fut = asyncio.run_coroutine_threadsafe(coro, _ensure_loop())
    return fut.result(timeout=timeout)


def _sweep_expired() -> None:
    now = time.time()
    dead = [k for k, v in _pending.items() if v.get("expires", 0) < now]
    for k in dead:
        _close_silently(k)


def _drop(monitor: str) -> dict | None:
    return _pending.pop(monitor, None)


def _close_silently(monitor: str) -> None:
    """API-thread context only (uses _submit). Inside loop coroutines,
    pop with _drop() and `await _close_state(st)` instead."""
    st = _drop(monitor)
    if not st:
        return
    try:
        _submit(_close_state(st), timeout=30.0)
    except Exception:
        pass


async def _close_state(st: dict) -> None:
    try:
        await st["ctx"].close()
    except Exception:
        pass
    try:
        await st["browser"].close()
    except Exception:
        pass
    try:
        await st["pw"].stop()
    except Exception:
        pass


async def _open_fresh(monitor: str) -> dict:
    from playwright.async_api import async_playwright

    from .browser import USER_AGENT, new_context

    pw = await async_playwright().start()
    browser, ctx = await new_context(pw, monitor, fresh=True)
    page = await ctx.new_page()
    await page.goto("https://www.instagram.com/accounts/login/", wait_until="domcontentloaded")
    await page.wait_for_timeout(4000)
    return {"pw": pw, "browser": browser, "ctx": ctx, "page": page, "ua": USER_AGENT}


async def _gate_attempt(st: dict, username: str, enc: str, extra: dict) -> dict:
    ctx = st["ctx"]
    cookies = await ctx.cookies()
    csrf = next((c["value"] for c in cookies if c.get("name") == "csrftoken"), "")
    headers = {
        "Accept": "*/*",
        "Content-Type": "application/x-www-form-urlencoded",
        "X-CSRFToken": csrf,
        "X-IG-App-ID": APP_ID,
        "X-Instagram-AJAX": "1",
        "X-Requested-With": "XMLHttpRequest",
        "Referer": "https://www.instagram.com/accounts/login/",
        "User-Agent": st["ua"],
    }
    form = {"username": username, "enc_password": enc, **extra}
    try:
        resp = await ctx.request.post(LOGIN_URL, form=form, headers=headers, timeout=20000)
        try:
            return await resp.json()
        except Exception:
            return {"status": f"http-{resp.status}"}
    except Exception as exc:
        return {"status": "net-error", "detail": type(exc).__name__}


async def _has_session(st: dict) -> bool:
    await asyncio.sleep(3)
    return any(c["name"] == "sessionid" for c in await st["ctx"].cookies())


async def _save(st: dict, monitor: str) -> bool:
    from .browser import lock_down, session_file

    if not await _has_session(st):
        return False
    dest = str(session_file(monitor))
    await st["ctx"].storage_state(path=dest)
    lock_down(session_file(monitor))
    return True


async def _begin_coro(monitor: str, username: str, password: str) -> dict:
    from . import checker

    st: dict | None = None
    try:
        if checker.backoff_active(monitor):
            return {"ok": False, "message": "Instagram is throttling this session right now. Wait ~30 min and retry."}
        st = await _open_fresh(monitor)
        import time as _t

        enc = f"#PWD_INSTAGRAM_BROWSER:0:{int(_t.time())}:{password}"
        data = await _gate_attempt(st, username, enc, {"queryParams": '{"next":"/"}'})
        if data.get("authenticated") is True:
            ok = await _save(st, monitor)
            return {"ok": ok, "message": "Session saved." if ok else "Login did not complete — retry."}
        if data.get("two_factor_required"):
            info = data.get("two_factor_info") or {}
            st["tid"] = info.get("two_factor_identifier") or ""
            st["username"] = username
            st["enc"] = enc  # reusable cipher, raw password never parked
            st["expires"] = time.time() + PENDING_TTL
            _pending[monitor] = st
            st = None  # parked for the code step, not closed
            return {"ok": False, "need_code": True, "message": "Instagram sent a 6-digit SMS code. Enter it here."}
        if data.get("checkpoint_url") or "checkpoint" in str(data):
            return {
                "ok": False,
                "message": "Instagram wants extra verification on this account. Finish one login on your phone first, then retry here.",
            }
        msg = str(data.get("message") or data)[:160]
        return {"ok": False, "message": f"Instagram refused the login ({msg}). Check username/password."}
    finally:
        if st is not None:
            await _close_state(st)


async def _finish_coro(monitor: str, code: str) -> dict:
    st = _pending.get(monitor)
    if st is None or st.get("expires", 0) < time.time():
        _drop(monitor)
        return {"ok": False, "message": "Code window expired. Start the login again."}
    username = st.get("username", "")
    data = await _gate_attempt(
        st, username, st.get("enc", ""), {"verificationCode": code, "two_factor_identifier": st.get("tid", "")}
    )
    if data.get("authenticated") is True:
        ok = await _save(st, monitor)
        _drop(monitor)
        await _close_state(st)
        return {"ok": ok, "message": "Session saved." if ok else "Code accepted but session did not stick — retry."}
    _drop(monitor)
    await _close_state(st)
    return {"ok": False, "message": "Code rejected by Instagram. Start the login again for a fresh code."}


def login(monitor: str, username: str, password: str, code: str | None = None) -> dict:
    """Thread-safe entry point for the API layer. Never logs the password."""
    if not _lock.acquire(blocking=False):
        return {"ok": False, "message": "Another login is in progress. Wait a minute and retry."}
    try:
        _sweep_expired()
        try:
            if code:
                return _submit(_finish_coro(monitor, code.strip()))
            return _submit(_begin_coro(monitor, username, password))
        except Exception as exc:
            _close_silently(monitor)
            return {"ok": False, "message": f"Login attempt failed ({type(exc).__name__}). Retry in a minute."}
        finally:
            try:
                del password
            except Exception:
                pass
    finally:
        _lock.release()
