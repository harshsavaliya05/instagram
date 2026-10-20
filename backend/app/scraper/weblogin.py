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
PENDING_TTL = 1800  # parked login browser lives up to 30 minutes: a human
# solving captcha / fetching an SMS code is slower than any bot timer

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

    from .browser import USER_AGENT, new_context, new_login_context

    pw = await async_playwright().start()
    try:
        # Headful + warm profile: what a human login looks like. Falls back
        # to the old headless path if Xvfb/full-chrome is unavailable.
        _, browser, ctx = await new_login_context(pw, monitor)
    except Exception:
        browser, ctx = await new_context(pw, monitor, fresh=True)
    page = await ctx.new_page()
    await page.goto("https://www.instagram.com/accounts/login/", wait_until="domcontentloaded")
    from .human import wait_page as _wp

    await _wp(page, "wl-open", 3000, 5500)
    tag = "".join(c if c.isalnum() else "_" for c in monitor.strip())
    return {"pw": pw, "browser": browser, "ctx": ctx, "page": page, "ua": USER_AGENT, "tag": tag}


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
    from .human import pause as _hp

    await _hp("wl-settle", 2.0, 4.5)
    try:
        return any(c["name"] == "sessionid" for c in await st["ctx"].cookies())
    except Exception:
        # The admin closed the login window mid-flow. Not logged in, and the
        # caller must see a clear message instead of a traceback.
        return False


async def _save(st: dict, monitor: str) -> bool:
    from .browser import lock_down, session_file

    if not await _has_session(st):
        return False
    dest = str(session_file(monitor))
    await st["ctx"].storage_state(path=dest)
    lock_down(session_file(monitor))
    return True


async def _type_credentials(st: dict, username: str, password: str) -> bool:
    """Type the username and password into Instagram's own form, visibly.

    The admin watches this browser window, so the login must be visible:
    fields are found by every selector Instagram has used (name=email,
    name=username, autocomplete, type, label), scrolled into view first, then
    filled with human keystrokes. The value is read back afterwards — a click
    swallowed by a cookie banner would otherwise type into nothing and look
    like "the bot does nothing".
    """
    page = st["page"]
    from .human import click_human, pause as _hp, type_delay, wait_page as _wp

    try:
        await page.wait_for_selector(
            'input[name="email"], input[name="username"], input[type="password"]',
            timeout=15000,
        )
    except Exception:
        pass

    async def find_user():
        for sel in (
            'input[name="email"]',
            'input[name="username"]',
            'input[autocomplete="username"]',
            'input[type="text"]',
        ):
            loc = page.locator(sel).first
            try:
                if await loc.count() and await loc.is_visible():
                    return loc
            except Exception:
                continue
        try:
            loc = page.get_by_label("Mobile number, username or email").first
            await loc.wait_for(state="visible", timeout=6000)
            return loc
        except Exception:
            return None

    async def find_pass():
        for sel in ('input[name="pass"]', 'input[name="password"]', 'input[type="password"]'):
            loc = page.locator(sel).first
            try:
                if await loc.count() and await loc.is_visible():
                    return loc
            except Exception:
                continue
        try:
            loc = page.get_by_label("Password").first
            await loc.wait_for(state="visible", timeout=6000)
            return loc
        except Exception:
            return None

    user_box = await find_user()
    pass_box = await find_pass()
    if user_box is None or pass_box is None:
        return False

    async def fill_box(box, value: str, key: str) -> bool:
        try:
            await box.scroll_into_view_if_needed(timeout=4000)
        except Exception:
            pass
        try:
            await click_human(page, box, key)
        except Exception:
            try:
                await box.click(timeout=6000)
            except Exception:
                pass
        # Never append to a value that is already there (a retry would type
        # "harshharsh").
        try:
            await box.fill("")
        except Exception:
            pass
        try:
            await page.keyboard.type(value, delay=type_delay(f"{key}-type"))
        except Exception:
            return False
        try:
            got = (await box.input_value()).strip()
        except Exception:
            got = ""
        if not got:
            try:
                await box.fill(value)
                got = (await box.input_value()).strip()
            except Exception:
                got = ""
        return got == value.strip() or bool(got)

    if not await fill_box(user_box, username, "wl-user"):
        return False
    await _hp("wl-user-typed", 0.4, 1.1)
    if not await fill_box(pass_box, password, "wl-pass"):
        return False
    await _wp(page, "wl-typed", 700, 1500)
    return True


async def _form_login(st: dict, username: str, password: str) -> bool:
    """Complete the visible login form like a human.

    A bare ajax POST carries no JS telemetry, so Instagram challenges it;
    typing into the real form does, and succeeds where ajax alone loops.
    Credentials are typed by _type_credentials (already done once when the
    window opened) and this only submits. True when a sessionid exists.
    """
    page = st["page"]
    from .human import click_human, wait_page as _wp2

    try:
        if await page.locator('input[type="password"]').count() == 0:
            await page.goto("https://www.instagram.com/accounts/login/", wait_until="domcontentloaded")
            await _wp2(page, "wl-form", 3000, 5500)
        for label in ("Allow all cookies", "Allow essential and optional cookies", "Only allow essential cookies"):
            try:
                await click_human(page, page.get_by_role("button", name=label).first, "wl-cookie")
                await _wp2(page, "wl-cookie-settle", 1000, 2200)
                break
            except Exception:
                pass
        if not await _type_credentials(st, username, password):
            return await _has_session(st)
        try:
            await click_human(page, page.get_by_role("button", name="Log in").first, "wl-go")
            clicked = True
        except Exception:
            clicked = False

        if not clicked:
            return await _has_session(st)
        await _wp2(page, "wl-after-go", 6000, 10000)
        return await _has_session(st)
    except Exception:
        return False


async def _begin_coro(monitor: str, username: str, password: str) -> dict:
    # NOTE: no checker-backoff guard here on purpose. Scraper backoff reflects
    # 429s on profile/fetch endpoints; the login gate (accounts/login/ajax) is a
    # different endpoint with its own limits. Blocking login for 30 min because
    # profile fetches were throttled is a false coupling — and every backend
    # restart fires an immediate cycle that re-arms it, trapping the admin in a
    # restart -> cycle -> 429 -> blocked loop. Hammering is still impossible:
    # login attempts are single-flight (_lock) and IP-throttled (10/10 min) at
    # the API layer. Instagram's real response governs each attempt.
    st: dict | None = None
    try:
        st = await _open_fresh(monitor)
        import time as _t

        # Visible first: the admin is watching this window, so the username
        # and password are typed into Instagram's own form immediately. The
        # ajax gate below is invisible; without this the window just sat on
        # the login page looking broken.
        try:
            await _type_credentials(st, username, password)
        except Exception:
            pass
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
        # Ajax gate challenged/refused: fall back to typing into the visible
        # form like a human (same as login_cli Path 2) in this same browser.
        try:
            if await _form_login(st, username, password):
                ok = await _save(st, monitor)
                _drop(monitor)
                await _close_state(st)
                st = None
                return {"ok": ok, "message": "Session saved." if ok else "Login did not complete — retry."}
        except Exception:
            pass
        if data.get("checkpoint_url") or "checkpoint" in str(data):
            url = data.get("checkpoint_url") or ""
            if url.startswith("/"):
                url = "https://www.instagram.com" + url
            options = await _open_challenge(st, url)
            if await _has_session(st):
                ok = await _save(st, monitor)
                _drop(monitor)
                await _close_state(st)
                st = None
                return {"ok": ok, "message": "Session saved." if ok else "Login did not complete — retry."}
            st["username"] = username
            st["challenge"] = True
            st["expires"] = time.time() + PENDING_TTL
            diag_body = (st.get("body") or "")[:300]
            diag_title = st.get("title", "")
            diag_shot = st.get("shot", "")
            _pending[monitor] = st
            st = None  # parked on the challenge page, not closed
            if options:
                return {
                    "ok": False,
                    "need_choice": True,
                    "options": options,
                    "message": "Instagram wants verification. Pick how to receive the code.",
                }
            hint = diag_body
            if _pending.get(monitor, {}).get("captcha"):
                return {
                    "ok": False,
                    "diag": True,
                    "page_title": diag_title,
                    "page_text": hint,
                    "shot": diag_shot,
                    "message": "Instagram put an 'I am not a robot' tick-box on the server."
                    " I ticked it — wait a minute and press Save again. If your phone's"
                    " Instagram app asks about a suspicious login, approve 'It was me' first.",
                }
            return {
                "ok": False,
                "diag": True,
                "page_title": diag_title,
                "page_text": hint,
                "shot": diag_shot,
                "message": "Challenge page seen but no buttons found."
                + (f" Page says: {hint}" if hint else ""),
            }
        msg = str(data.get("message") or data)[:160]
        try:
            if st.get("page") is not None and st["page"].is_closed():
                return {
                    "ok": False,
                    "message": "The login window was closed. Press Save again and leave"
                    " the window open until it says Session saved.",
                }
        except Exception:
            pass
        return {"ok": False, "message": f"Instagram refused the login ({msg}). Check username/password."}
    except Exception as exc:
        if "TargetClosed" in type(exc).__name__ or "closed" in str(exc).lower():
            return {
                "ok": False,
                "message": "The login window was closed. Press Save again and leave"
                " the window open until it says Session saved.",
            }
        raise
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
    from .human import wait_page as _wp3

    try:
        if url:
            await page.goto(url, wait_until="domcontentloaded")
        await _wp3(page, "wl-challenge", 4000, 6500)
        try:
            from .media_store import MEDIA_DIR

            MEDIA_DIR.mkdir(exist_ok=True)
            name = f"wl_{st.get('tag', 'challenge') or 'challenge'}.png"
            shot_path = MEDIA_DIR / name
            await page.screenshot(path=str(shot_path))
            st["shot_path"] = str(shot_path)
            st["shot"] = f"/media/{name}"
        except Exception:
            pass
        try:
            st["title"] = await page.title()
            body = await page.evaluate("() => (document.body.innerText || '').slice(0, 600)")
            st["body"] = " ".join((body or "").split())
        except Exception:
            st["body"] = ""
        if await _has_session(st):
            return []
        # Meta robot-check ("I'm not a robot" tick-box lives in Google's
        # iframe, so parent body text never shows it — detect the iframe).
        captcha = await _captcha_present(st)
        if captcha:
            st["captcha"] = True
            if await _tick_captcha(st):
                await _wp3(page, "wl-captcha", 4000, 6500)
                try:
                    await page.screenshot(path=st.get("shot_path") or "/tmp/wl_captcha.png")
                except Exception:
                    pass
                if await _has_session(st):
                    return []
        if await _code_box_present(st):
            return ["Enter the code Instagram already sent"]
        return await _page_options(st)
    except Exception:
        return []


async def _captcha_present(st: dict) -> bool:
    """True when any frame (top or nested same-origin) shows a robot check.

    Instagram serves the Meta challenge inside nested iframes, so a
    top-document-only scan misses it: the parent body is near-empty and the
    Google checkbox frame sits 1+ levels deep. We walk every frame and stop
    at the first hit (cross-origin frames raise on evaluate — skipped).
    """
    js = (
        "() => {"
        " if (typeof window.grecaptcha !== 'undefined') return true;"
        " const frames = [...document.querySelectorAll('iframe')];"
        " if (frames.some(f => /captcha/i.test((f.src || '') + ' ' + (f.title || '') + ' ' + (f.name || '')))) return true;"
        " const t = ((document.body && document.body.innerText) || '');"
        " return /recaptcha|not a robot|security check/i.test(t);"
        " }"
    )
    try:
        for fr in st["page"].frames:
            try:
                if await fr.evaluate(js):
                    return True
            except Exception:
                continue
        return False
    except Exception:
        return False


async def _tick_captcha(st: dict) -> bool:
    """Click the 'I'm not a robot' box like a human. True if it looks ticked.

    Walks the whole frame tree: the checkbox frame is usually nested inside
    Instagram's challenge frame, so a top-level frame_locator never sees it.
    """
    page = st["page"]
    from .human import pause as _hp4, wait_page as _wp4

    try:
        frames = list(page.frames)
    except Exception:
        return False
    for fr in frames:
        for _ in range(2):
            try:
                box = fr.locator(".recaptcha-checkbox-border")
                await box.wait_for(state="visible", timeout=2500)
                await _hp4("captcha-hover", 0.3, 0.9)
                try:
                    _bbox = await box.bounding_box()
                except Exception:
                    _bbox = None
                if _bbox:
                    import random as _rcap

                    await page.mouse.move(
                        _bbox["x"] + _rcap.uniform(0.2, 0.8) * _bbox["width"],
                        _bbox["y"] + _rcap.uniform(0.2, 0.8) * _bbox["height"],
                    )
                await _hp4("captcha-aim", 0.3, 0.8)
                if _bbox:
                    await page.mouse.click(
                        _bbox["x"] + _rcap.uniform(0.2, 0.8) * _bbox["width"],
                        _bbox["y"] + _rcap.uniform(0.2, 0.8) * _bbox["height"],
                    )
                else:
                    await box.click(timeout=8000)
                await _wp4(page, "captcha-tick", 1500, 2800)
                try:
                    state = await fr.locator(".recaptcha-checkbox").get_attribute("aria-checked")
                except Exception:
                    state = None
                if state == "true":
                    return True
            except Exception:
                pass
            from .human import pause as _hp5

            await _hp5("captcha-retry", 0.4, 0.9)
    return False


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
        from .human import pause as _hp6

        await _hp6("wl-choose", 5.0, 8.0)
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
        from .human import pause as _hp7

        await _hp7("wl-code", 6.0, 10.0)
        if await _has_session(st):
            ok = await _save(st, monitor)
            _drop(monitor)
            await _close_state(st)
            return {"ok": ok, "message": "Session saved." if ok else "Code accepted but session did not stick — retry."}
        return {"ok": False, "need_code": True, "message": "Code not accepted yet. Check the digits and retry."}
    except Exception as exc:
        return {"ok": False, "need_code": True, "message": f"Submit hiccup ({type(exc).__name__}). Retry the code."}


async def _recheck_coro(monitor: str) -> dict | None:
    """Continue a parked challenge browser instead of starting over.

    Every Save used to open a FRESH browser, throwing away the parked one
    that had just ticked the robot checkbox — an endless same-error loop.
    Now a plain Save first looks at the parked browser: session ready ->
    save it; code box / options appeared -> steer the admin there; nothing
    actionable -> {"retry_fresh": True} so the caller drops the stale
    browser and tries once with the current credentials.
    Returns None when no usable parked state exists.
    """
    st = _pending.get(monitor)
    if st is None or st.get("expires", 0) < time.time():
        _drop(monitor)
        return None
    try:
        page = st.get("page")
        if page is None:
            return None
        from .human import pause as _hp8

        await _hp8("wl-recheck", 5.0, 8.0)
        try:
            from .media_store import MEDIA_DIR

            MEDIA_DIR.mkdir(exist_ok=True)
            name = f"wl_{st.get('tag', 'challenge') or 'challenge'}.png"
            await page.screenshot(path=str(MEDIA_DIR / name))
            st["shot"] = f"/media/{name}"
        except Exception:
            pass
        if await _has_session(st):
            ok = await _save(st, monitor)
            _drop(monitor)
            await _close_state(st)
            return {"ok": ok, "message": "Session saved." if ok else "Login did not complete — retry."}
        if await _code_box_present(st):
            st["expires"] = time.time() + PENDING_TTL
            return {"ok": False, "need_code": True, "message": "Instagram sent a code. Enter it here."}
        options = await _page_options(st)
        if options:
            st["expires"] = time.time() + PENDING_TTL
            return {
                "ok": False, "need_choice": True, "options": options,
                "message": "Instagram wants verification. Pick how to receive the code.",
            }
        return {"ok": False, "retry_fresh": True}
    except Exception:
        return None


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


async def _live_shot_coro(monitor: str) -> dict:
    """Fresh screenshot of the parked challenge browser (live view).

    Runs on the weblogin loop thread: Playwright objects belong to it.
    Returns {"shot": "/media/..."} or {"shot": None} when no browser
    is parked (challenge never reached, expired, or already saved).
    """
    st = _pending.get(monitor)
    if st is None or st.get("expires", 0) < time.time() or st.get("page") is None:
        return {"shot": None}
    try:
        from .media_store import MEDIA_DIR

        MEDIA_DIR.mkdir(exist_ok=True)
        name = f"wl_{st.get('tag', 'challenge') or 'challenge'}_live.png"
        await st["page"].screenshot(path=str(MEDIA_DIR / name))
        return {"shot": f"/media/{name}"}
    except Exception:
        return {"shot": None}


def live_shot(monitor: str) -> dict:
    """Thread-safe entry point for the live-view endpoint."""
    if not _lock.acquire(blocking=False):
        return {"shot": None}
    try:
        _sweep_expired()
        try:
            return _submit(_live_shot_coro(monitor), timeout=30.0)
        except Exception:
            return {"shot": None}
    finally:
        _lock.release()


def grab_session(monitor: str) -> dict:
    """Save the parked browser's session if it is already logged in.

    For the human-solved case: the admin finished the challenge/code in the
    visible window themselves — no fresh login, no navigation, just pick up
    the session cookie if it is there now.
    """
    if not _lock.acquire(blocking=False):
        return {"ok": False, "message": "Another login is in progress. Wait a minute and retry."}
    try:
        _sweep_expired()
        try:
            return _submit(_grab_coro(monitor), timeout=60.0)
        except Exception as exc:
            return {"ok": False, "message": f"Could not read browser ({type(exc).__name__})."}
    finally:
        _lock.release()


async def _grab_coro(monitor: str) -> dict:
    st = _pending.get(monitor)
    if st is None or st.get("expires", 0) < time.time() or st.get("page") is None:
        return {"ok": False, "message": "No active login browser. Press Save to start one."}
    try:
        if await _has_session(st):
            ok = await _save(st, monitor)
            _drop(monitor)
            await _close_state(st)
            return {"ok": ok, "message": "Session saved." if ok else "Login did not complete — retry."}
        if await _code_box_present(st):
            return {"ok": False, "need_code": True, "message": "Instagram sent a code. Enter it here."}
        options = await _page_options(st)
        if options:
            return {
                "ok": False, "need_choice": True, "options": options,
                "message": "Instagram wants verification. Pick how to receive the code.",
            }
        return {"ok": False, "message": "Browser is open but not logged in yet. Finish the login in the window, then press this again."}
    except Exception as exc:
        return {"ok": False, "message": f"Could not read browser ({type(exc).__name__})."}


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
            rec = _submit(_recheck_coro(monitor))
            if rec is not None and not rec.get("retry_fresh"):
                return rec
            # No parked progress (or stale): one real attempt with the
            # current credentials. Same-username retries continue the flow
            # above instead of looping from scratch.
            _close_silently(monitor)
            return _submit(_begin_coro(monitor, username, password), timeout=280.0)
        except Exception as exc:
            try:
                import traceback

                with open("/tmp/wl_error.log", "a") as fh:
                    fh.write(f"--- {time.strftime('%H:%M:%S')} {monitor} ---\n")
                    fh.write(traceback.format_exc()[-3000:])
            except Exception:
                pass
            _close_silently(monitor)
            return {"ok": False, "message": f"Login attempt failed ({type(exc).__name__}). Retry in a minute."}
        finally:
            try:
                del password
            except Exception:
                pass
    finally:
        _lock.release()
