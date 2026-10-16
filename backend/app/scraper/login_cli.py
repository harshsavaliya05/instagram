"""One-time login per monitor. Password is typed, used once, never saved.

Usage (from backend/):
    .venv/bin/python -m app.scraper.login_cli --monitor "Monitor 01" --username mydummy1

Path 1: Instagram's own web login gate, called from inside this browser
context — no UI fights, cookies land exactly like a normal login. If
Instagram demands an SMS code, it is asked right here in the terminal.
Path 2 (fallback): type into the visible form like a human.

Only cookies (storage_state) are saved to .sessions/<Monitor>.json
with owner-only permissions. A session is NEVER saved without proof
(a sessionid cookie) that the login really completed.
"""

import argparse
import asyncio
import getpass
import time

from playwright.async_api import Browser, BrowserContext, async_playwright

from .browser import USER_AGENT, lock_down, new_context, session_file

APP_ID = "936619743392459"  # Instagram web client id (public, in page source)
LOGIN_URL = "https://www.instagram.com/accounts/login/ajax/"


async def _api_login(ctx: BrowserContext, username: str, password: str) -> bool:
    """Returns True when a sessionid cookie now exists in the context."""
    cookies = await ctx.cookies()
    csrf = next((c["value"] for c in cookies if c.get("name") == "csrftoken"), "")
    enc = f"#PWD_INSTAGRAM_BROWSER:0:{int(time.time())}:{password}"
    headers = {
        "Accept": "*/*",
        "Content-Type": "application/x-www-form-urlencoded",
        "X-CSRFToken": csrf,
        "X-IG-App-ID": APP_ID,
        "X-Instagram-AJAX": "1",
        "X-Requested-With": "XMLHttpRequest",
        "Referer": "https://www.instagram.com/accounts/login/",
        "User-Agent": USER_AGENT,
    }

    async def attempt(extra: dict) -> dict:
        form = {"username": username, "enc_password": enc, **extra}
        resp = await ctx.request.post(LOGIN_URL, form=form, headers=headers, timeout=20000)
        try:
            return await resp.json()
        except Exception:
            return {"status": f"http-{resp.status}"}

    data = await attempt({"queryParams": '{"next":"/"}'})
    if data.get("authenticated") is True:
        return await _has_session(ctx)
    if data.get("two_factor_required"):
        info = data.get("two_factor_info") or {}
        tid = info.get("two_factor_identifier") or ""
        code = input("Instagram SMS code (6 digits, check the dummy's phone): ").strip()
        if not code:
            print("No code entered — login cancelled.")
            return False
        data2 = await attempt({"verificationCode": code, "two_factor_identifier": tid})
        if data2.get("authenticated") is True:
            return await _has_session(ctx)
        print("Code rejected:", str(data2)[:200])
        return False
    if data.get("checkpoint_url") or data.get("status") == "fail" and "checkpoint" in str(data):
        print("Instagram wants extra verification (checkpoint). Use --headed to finish it in a window.")
        return False
    print("Login gate says:", str(data)[:200])
    return await _has_session(ctx)


async def _captcha_present(page) -> bool:
    try:
        return await page.evaluate(
            "() => !!document.querySelector('iframe[src*=\"recaptcha\"], iframe[title*=\"CAPTCHA\"], iframe[title*=\"captcha\"]')"
        )
    except Exception:
        return False


async def _tick_captcha(page) -> bool:
    from .human import click_human, pause as _hp, wait_page as _wp

    for _ in range(2):
        try:
            frame = page.frame_locator("iframe[title*='CAPTCHA'], iframe[title*='captcha']")
            box = frame.locator(".recaptcha-checkbox-border")
            await box.wait_for(state="visible", timeout=8000)
            await click_human(page, box, "lc-captcha")
            await _wp(page, "lc-captcha-settle", 3000, 5500)
            state = await frame.locator(".recaptcha-checkbox").get_attribute("aria-checked")
            if state == "true":
                return True
        except Exception:
            pass
        await _hp("lc-captcha-retry", 1.5, 3.0)
    return False


async def _solve_challenge(page, ctx: BrowserContext) -> bool:
    """After any submit without a session, assume verification is needed.
    No keyword-guessing: screenshot + state print, then take the code in
    the terminal and type it into the form ourselves (3 tries)."""
    from .human import pause as _hp, wait_page as _wp

    await _hp("lc-challenge", 5.0, 8.0)
    if await _has_session(ctx):
        return True
    try:
        print("page now:", page.url)
        shot = "/tmp/lc_challenge.png"
        await page.screenshot(path=shot)
        print("screenshot:", shot)
    except Exception:
        pass
    # Auto-tick Meta robot-check if present (same as weblogin path).
    try:
        if await _captcha_present(page):
            print("Robot check found, ticking box...")
            if await _tick_captcha(page):
                print("Box ticked, waiting...")
                await _wp(page, "lc-ticked", 8000, 12000)
                if await _has_session(ctx):
                    return True
            else:
                print("Could not auto-tick box, continue manually.")
    except Exception:
        pass
    print("No session yet — Instagram is holding the door.")
    try:
        btns = await page.evaluate(
            """() => [...document.querySelectorAll('button, [role=button], a')]
                .map(e => (e.innerText || '').trim().replace(/\\s+/g, ' ').slice(0, 60))
                .filter(t => t.length > 0).slice(0, 12)"""
        )
        print("options on screen:")
        for i, b in enumerate(btns or [], 1):
            print(f"  {i}. {b}")
        pick = input("Option number that continues verification (or Enter if a code box is visible): ").strip()
        if pick.isdigit():
            idx = int(pick) - 1
            await _hp("lc-pick", 0.8, 2.0)
            await page.evaluate(
                """(idx) => {
                    const els = [...document.querySelectorAll('button, [role=button], a')].filter(e => (e.innerText || '').trim().length > 0);
                    if (els[idx]) els[idx].click();
                }""",
                idx,
            )
            await _hp("lc-picked", 5.0, 8.0)
    except Exception as exc:
        print("option click failed:", type(exc).__name__)
    for _ in range(3):
        code = input("Verification code (SMS/email, or Enter to stop): ").strip()
        if not code:
            return False
        try:
            ok = await page.evaluate(
                """(code) => {
                    const inputs = [...document.querySelectorAll('input')];
                    const box = inputs.find(i => (i.name || '').includes('security') || i.maxLength === 6 || (i.placeholder || '').toLowerCase().includes('code')) || inputs[0];
                    if (!box) return 'no-input';
                    box.focus();
                    document.execCommand('selectAll', false, null);
                    document.execCommand('insertText', false, code);
                    box.dispatchEvent(new Event('input', {bubbles: true}));
                    box.dispatchEvent(new Event('change', {bubbles: true}));
                    const btns = [...document.querySelectorAll('button, [role=button]')];
                    const b = btns.find(e => /verify|submit|continue|confirm|next|ok/i.test((e.innerText || '').trim()));
                    if (b) { b.click(); return 'submitted'; }
                    return 'filled-no-button';
                }""",
                code,
            )
            print("challenge:", ok)
        except Exception as exc:
            print("challenge fill failed:", type(exc).__name__)
            continue
        await _hp("lc-code", 6.0, 10.0)
        if await _has_session(ctx):
            return True
    return await _has_session(ctx)


async def _has_session(ctx: BrowserContext) -> bool:
    from .human import pause as _hps

    await _hps("lc-settle", 2.0, 4.5)
    return any(c["name"] == "sessionid" for c in await ctx.cookies())


async def _finish(ctx: BrowserContext, browser: Browser, monitor: str) -> bool:
    if not await _has_session(ctx):
        print("LOGIN NOT COMPLETE: no session cookie — nothing saved. Retry.")
        await browser.close()
        return False
    dest = str(session_file(monitor))
    await ctx.storage_state(path=dest)
    lock_down(session_file(monitor))
    print(f"Session saved: {dest} (owner-only permissions)")
    await browser.close()
    return True


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--monitor", required=True, help='e.g. "Monitor 01"')
    ap.add_argument("--username", required=True)
    ap.add_argument("--headed", action="store_true", help="show browser window (for OTP)")
    args = ap.parse_args()

    password = getpass.getpass("Instagram password (used once, never stored): ")

    async with async_playwright() as pw:
        browser, ctx = await new_context(pw, args.monitor, headless=not args.headed)
        page = await ctx.new_page()
        from .human import click_human as _lc, pause as _hp2, type_delay as _td, wait_page as _wp2

        try:
            await page.goto("https://www.instagram.com/accounts/login/", wait_until="domcontentloaded")
            await _wp2(page, "lc-open", 3000, 5500)

            if await _api_login(ctx, args.username, password):
                del password
                await _finish(ctx, browser, args.monitor)
                return

            print("API login did not complete — falling back to form typing.")
            for label in ("Allow all cookies", "Allow essential and optional cookies", "Only allow essential cookies"):
                try:
                    await _lc(page, page.get_by_role("button", name=label).first, "lc-cookie")
                    await _wp2(page, "lc-cookie-settle", 1000, 2200)
                    break
                except Exception:
                    pass
            filled = False
            try:
                user_box = page.get_by_label("Mobile number, username or email")
                pass_box = page.get_by_label("Password")
                await _lc(page, user_box, "lc-user")
                await page.keyboard.type(args.username, delay=_td("lc-type-u"))
                await _lc(page, pass_box, "lc-pass")
                await page.keyboard.type(password, delay=_td("lc-type-p"))
                await _wp2(page, "lc-typed", 1000, 2200)
                filled = True
            except Exception:
                print("Login form not found — session may already be valid.")
            if filled:
                try:
                    await _lc(page, page.get_by_role("button", name="Log in").first, "lc-go")
                    print("submit: clicked")
                    if await _solve_challenge(page, ctx):
                        print("Challenge cleared.")
                    else:
                        print("Still no session after submit — press Enter to close, or Ctrl+C.")
                        input()
                except Exception as exc:
                    print("submit failed:", type(exc).__name__)
        finally:
            del password
        ok = await _finish(ctx, browser, args.monitor)
        if not ok:
            try:
                shot = f"/tmp/login_{args.monitor.replace(' ', '_')}.png"
                # ctx may be closed by _finish; reopen page ref guardedly
                await page.screenshot(path=shot)
                print("screenshot:", shot)
            except Exception:
                pass


if __name__ == "__main__":
    asyncio.run(main())
