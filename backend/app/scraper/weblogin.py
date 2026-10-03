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
            url = data.get("checkpoint_url") or ""
            if url.startswith("/"):
                url = "https://www.instagram.com" + url
            options = await _open_challenge(st, url)
            st["username"] = username
            st["challenge"] = True
            st["expires"] = time.time() + PENDING_TTL
            _pending[monitor] = st
            st = None  # parked on the challenge page, not closed
            if options:
                return {
                    "ok": False,
                    "need_choice": True,
                    "options": options,
                    "message": "Instagram wants verification. Pick how to receive the code.",
                }
            return {
                "ok": False,
                "message": "Instagram opened a verification page but showed no options. Finish one login on your phone, then retry here.",
            }
        msg = str(data.get("message") or data)[:160]
        return {"ok": False, "message": f"Instagram refused the login ({msg}). Check username/password."}
    finally:
        if st is not None:
            await _close_state(st)


_OPTIONS_JS = """() => [...document.querySelectorAll('button, [role=button], a')]
    .map(e => (e.innerText || '').trim().replace(/\\s+/g, ' ').slice(0, 60))
    .filter(t => t.length > 1).slice(0, 8)"""

_CLICK_JS = """(idx) => {
    const els = [...document.querySelectorAll('button, [role=button], a')]
        .filter(e => (e.innerText || '').trim().length > 1);
    if (!els[idx]) return 'no-such-option';
    els[idx].click();
    return 'clicked';
}"""

_CODE_SUBMIT_JS = """(code) => {
    const inputs = [...document.querySelectorAll('input')];
    const box = inputs.find(i => (i.name || '').includes('security')
        || inputs.find(i => i.maxLength === 6)
        || inputs.find(i => (i.placeholder || '').toLowerCase().includes('code'))
        || inputs[0];
    if (!box) return 'no-input';
    box.focus();
    document.execCommand('selectAll', false, null);
    document.execCommand('insertText', false, code);
    box.dispatchEvent(new Event('input', {bubbles: true}));
    box.dispatchEvent(new Event('change', {bubbles: true}));
    const btns = [...document.querySelectorAll('button, [role=button]')];
    const b = btns.find(e => /verify|submit|continue|confirm|next|ok|send/i.test((e.innerText || '').trim()));
    if (b) { b.click(); return 'submitted'; }
    return 'filled-no-button';
}"""


async def _page_options(st: dict) -> list[str]:
    try:
        return await st["page"].evaluate(_OPTIONS_JS) or []
    except Exception:
        return []


async def _open_challenge(st: dict, url: str) -> list[str]:
    """Land on Instagram's verification page inside the login attempt."""
    page = st["page"]
    try:
        if url:
            await page.goto(url, wait_until="domcontentloaded")
        await page.wait_for_timeout(6000)
        if await _has_session(st):
            return []
        if await _code_box_present(st):
            return ["Enter the code Instagram already sent"]
        return await _page_options(st)
    except Exception:
        return []


async def _code_box_present(st: dict) -> bool:
    try:
        return await st["page"].evaluate(
            "() => [...document.querySelectorAll('input')].length > 0"
            " && /code|security|confirm|verif/i.test(document.body.innerText || '')"
        )
    except Exception:
        return False


async def _choose_coro(monitor: str, idx: int) -> dict:
    st = _pending.get(monitor)
    if st is None or st.get("expires", 0) < time.time() or not st.get("challenge"):
        _drop(monitor)
        return {"ok": False, "message": "Verification window expired. Start the login again."}
    try:
        res = await st["page"].evaluate(_CLICK_JS, idx)
        if res != "clicked":
            return {"ok": False, "need_choice": True, "options": await _page_options(st),
                    "message": "That option did not respond. Pick another."}
        await asyncio.sleep(6)
        if await _has_session(st):
            ok = await _save(st, monitor)
            _drop(monitor)
            await _close_state(st)
            return {"ok": ok, "message": "Session saved." if ok else "Login did not complete — retry."}
        st["expires"] = time.time() + PENDING_TTL
        if await _code_box_present(st):
            return {"ok": False, "need_code": True, "message": "Code sent. Enter it here."}
        return {"ok": False, "need_choice": True, "options": await _page_options(st),
                "message": "Pick how to receive the code."}
    except Exception as exc:
        _drop(monitor)
        try:
            await _close_state(st)
        except Exception:
            pass
        return {"ok": False, "message": f"Verification step failed ({type(exc).__name__}). Start again."}


async def _challenge_code_coro(monitor: str, code: str) -> dict:
    st = _pending.get(monitor)
    if st is None or st.get("expires", 0) < time.time():
        _drop(monitor)
        return {"ok": False, "message": "Code window expired. Start the login again."}
    try:
        res = await st["page"].evaluate(_CODE_SUBMIT_JS, code)
        if res == "no-input":
            return {"ok": False, "need_choice": True, "options": await _page_options(st),
                    "message": "No code box on the page yet. Pick an option first."}
        await asyncio.sleep(8)
        if await _has_session(st):
            ok = await _save(st, monitor)
            _drop(monitor)
            await _close_state(st)
            return {"ok": ok, "message": "Session saved." if ok else "Code accepted but session did not stick — retry."}
        return {"ok": False, "need_code": True, "message": "Code not accepted yet. Check the digits and retry."}
    except Exception as exc:
        return {"ok": False, "need_code": True, "message": f"Submit hiccup ({type(exc).__name__}). Retry the code."}


async def _finish_coro(monitor: str, code: str) -> dict:
    st = _pending.get(monitor)
    if st is not None and st.get("challenge"):
        return await _challenge_code_coro(monitor, code)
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


def login(monitor: str, username: str, password: str, code: str | None = None, choice: int | None = None) -> dict:
    """Thread-safe entry point for the API layer. Never logs the password."""
    if not _lock.acquire(blocking=False):
        return {"ok": False, "message": "Another login is in progress. Wait a minute and retry."}
    try:
        _sweep_expired()
        try:
            if choice is not None:
                return _submit(_choose_coro(monitor, choice))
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
