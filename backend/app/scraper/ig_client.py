"""Instagram web-API fetch layer over the logged-in Playwright context.

Security rules:
- BASE is allowlisted: no user-controlled URL is ever fetched.
- Short timeouts (15s), max 2 retries with small jitter. No hammering.
- Errors are classified: auth (session dead) / rate-limit (back off) /
  not-found (renamed or gone). Callers never get raw tracebacks.
- Passwords never touch this module. Only session cookies in the
  Playwright context are used.
"""

from __future__ import annotations

import asyncio
import random
import time

from playwright.async_api import BrowserContext

from .detect import FollowFresh, MediaFresh, ProfileFresh, valid_code, valid_handle, valid_pk
from .pool import work_slot

BASE = "https://www.instagram.com"
APP_ID = "936619743392459"  # Instagram web client id (public, in page source)
TIMEOUT_MS = 15000
MAX_RETRIES = 2
FEED_PAGES = 5
FEED_COUNT = 18
FOLLOW_PAGES_MAX = 60  # ~3000 follows cap: bounded loop, never infinite
FOLLOW_COUNT = 50
# Following pages are scrolled to the very end like a human: open the list,
# scroll with a slow random 3-8s beat (never the same beat twice), until no
# more loads. Completeness of the list matters more than gap length (partial
# lists are discarded by validation anyway, never alerted on).
FOLLOW_GAP_MIN = 3.0
FOLLOW_GAP_MAX = 8.0
_follow_last_gap = 0.0


def _human_gap() -> float:
    """Random 3-8s pause, never repeating the previous one back-to-back."""
    global _follow_last_gap
    g = round(random.uniform(FOLLOW_GAP_MIN, FOLLOW_GAP_MAX), 2)
    if abs(g - _follow_last_gap) < 0.05:
        g = round(min(FOLLOW_GAP_MAX, g + 0.37), 2)
    _follow_last_gap = g
    return g


class IgError(Exception):
    pass


class IgAuthError(IgError):
    """Session dead / checkpoint / OTP — needs human re-login."""


class IgRateLimit(IgError):
    """429 or rate text — back off, do not retry aggressively."""


class IgNotFound(IgError):
    """Profile/endpoint 404 — renamed, deleted, or never existed."""


def _base_headers(csrftoken: str = "") -> dict[str, str]:
    h = {
        "Accept": "application/json",
        "X-IG-App-ID": APP_ID,
        "X-Requested-With": "XMLHttpRequest",
        "Referer": BASE + "/",
    }
    if csrftoken:
        h["X-CSRFToken"] = csrftoken
    return h


def _safe_int(v) -> int:
    try:
        return max(0, int(v or 0))
    except (TypeError, ValueError):
        return 0


# ctx.cookies() is a CDP round-trip per call. Profiles/stories/feed/following
# fire many requests back to back on the SAME context, so the csrf token is
# cached per context and refreshed on auth failures. Saves ~1 round-trip per
# request (a big share of total load at 50 targets x 10 monitors).
_csrf_cache: dict[int, tuple[float, str]] = {}
CSRF_TTL_SEC = 300.0
AUTH_RESET_AT: dict[int, float] = {}


def invalidate_csrf(ctx: BrowserContext) -> None:
    """Drop cached tokens — used after any auth/rate-limit signal."""
    key = id(ctx)
    _csrf_cache.pop(key, None)
    AUTH_RESET_AT[key] = time.monotonic()


async def _csrf(ctx: BrowserContext) -> str:
    key = id(ctx)
    stamp, val = _csrf_cache.get(key, (0.0, ""))
    if val and time.monotonic() - stamp < CSRF_TTL_SEC:
        return val
    _log_api(-1, 0.0, "csrf -> reading cookies")
    cookies = await ctx.cookies()
    _log_api(-1, 0.0, "csrf -> cookies ok")
    val = next((c["value"] for c in cookies if c.get("name") == "csrftoken"), "")
    _csrf_cache[key] = (time.monotonic(), val)
    return val


async def _log_api(status: int, secs: float, path: str) -> None:
    """Append every API round-trip to /tmp/ig_api.log — the ground truth for
    "is the API working". Slow or throttled calls are the ones we chase."""
    try:
        from datetime import datetime as _dt
        with open("/tmp/ig_api.log", "a", encoding="utf-8") as fh:
            fh.write(f"{_dt.now():%H:%M:%S} {status:>4} {secs:6.2f}s {path}\n")
    except Exception:
        pass


async def _api_get(ctx: BrowserContext, path: str, params: dict | None = None) -> tuple[int, dict | list | None]:
    """GET an allowlisted /api path. Returns (status, json-or-None)."""
    # Security: hard allowlist. `assert` is stripped under `python -O`,
    # so this MUST be a real raise — it is the only thing standing between
    # a caller-supplied path and an off-allowlist fetch.
    # Rejects absolute URLs, protocol-relative paths, `..` traversal, doubled
    # slashes, query/fragment smuggling and anything outside the allowlist.
    if (
        not path.startswith("/api/v1/")
        or "://" in path
        or ".." in path
        or "//" in path
        or "?" in path
        or "#" in path
        or "\\" in path
        or "\n" in path
        or " " in path
    ):
        raise IgError("refused: only /api/v1/* paths may be fetched")
    csrf = await _csrf(ctx)
    _log_api(-1, 0.0, f"{path} -> csrf-ok")
    last_status = 0
    for attempt in range(MAX_RETRIES + 1):
        try:
            t0 = time.monotonic()
            _log_api(-1, 0.0, f"{path} -> sending")
            # Slot guards CONCURRENT network ops only — all human pauses
            # (gaps, story waits) sleep outside it so monitors never stall.
            async with work_slot:
                # Hard Python-side deadline: Playwright's own timeout has been
                # seen to sit forever on a wedged context, and a check that
                # hangs burns the whole cycle. This abort releases the slot.
                resp = await asyncio.wait_for(
                    ctx.request.get(
                        BASE + path,
                        params=params or {},
                        headers=_base_headers(csrf),
                        timeout=TIMEOUT_MS,
                    ),
                    timeout=(TIMEOUT_MS / 1000.0) + 5.0,
                )
            _log_api(resp.status, time.monotonic() - t0, path)
            last_status = resp.status
            if resp.status == 200:
                try:
                    return 200, await resp.json()
                except Exception:
                    return 200, None
            if resp.status == 429:
                raise IgRateLimit(f"429 on {path}")
            if resp.status == 404:
                raise IgNotFound(f"404 on {path}")
            body = ""
            try:
                body = (await resp.text())[:200].lower()
            except Exception:
                pass
            if resp.status in (400, 401, 403) and any(
                k in body for k in ("login_required", "checkpoint", "consent", "spam")
            ):
                invalidate_csrf(ctx)  # token may have rotated
                raise IgAuthError(f"{resp.status} auth on {path}")
            if resp.status in (401, 403):
                invalidate_csrf(ctx)
                raise IgAuthError(f"{resp.status} on {path}")
            # Other 5xx/transient: one more try, then give up quietly.
            if attempt < MAX_RETRIES:
                from .human import pause as _hp

                await _hp("api-retry", 2.0, 5.0)
        except (IgAuthError, IgRateLimit, IgNotFound):
            raise
        except Exception as exc:
            _log_api(0, time.monotonic() - t0, f"{path} EXC:{type(exc).__name__}")
            if attempt < MAX_RETRIES:
                from .human import pause as _hp2

                await _hp2("api-retry", 2.0, 5.0)
    if last_status == 429:
        raise IgRateLimit(f"429 on {path}")
    raise IgError(f"GET {path} failed (status {last_status})")


def _img_of(node: dict) -> str:
    try:
        cands = (node.get("image_versions2") or {}).get("candidates") or []
        return cands[0].get("url", "") if cands else ""
    except Exception:
        return ""


async def fetch_profile(ctx: BrowserContext, username: str) -> ProfileFresh:
    status, data = await _api_get(
        ctx, "/api/v1/users/web_profile_info/", {"username": username.lower()}
    )
    _ = status
    user = (data or {}).get("data", {}).get("user", {}) if isinstance(data, dict) else {}
    if not user or not user.get("pk"):
        raise IgNotFound(f"no user in profile response for {username}")
    return ProfileFresh(
        username=str(user.get("username") or username.lower()),
        uid=str(user.get("pk") or user.get("id") or ""),
        bio=str(user.get("biography") or ""),
        pic_url=str(user.get("profile_pic_url_hd") or user.get("profile_pic_url") or ""),
        followers=_safe_int(user.get("follower_count")),
        following=_safe_int(user.get("following_count")),
        media_count=_safe_int(user.get("media_count")),
        is_private=bool(user.get("is_private")),
    )


def _parse_feed_item(it: dict) -> MediaFresh | None:
    try:
        pk = str(it.get("pk") or it.get("id") or "")
        if not valid_pk(pk):
            return None
        pt = str(it.get("product_type") or "")
        kind = "reel" if ("clips" in pt or it.get("media_type") == 2 and pt == "clips") else "post"
        if "clips" in pt:
            kind = "reel"
        code = str(it.get("code") or "")
        cap = it.get("caption")
        caption = str((cap or {}).get("text") or "") if isinstance(cap, dict) else str(cap or "")
        return MediaFresh(
            pk=pk, kind=kind,
            code=code if valid_code(code) else "",
            caption=caption[:2000],
            taken_at=int(it.get("taken_at") or 0),
            image_url=_img_of(it),
        )
    except Exception:
        return None


FEED_PAGES = 5
FEED_ANCHOR_PAGES = 15  # anchor mode cap: fetch until a known post reappears


async def fetch_feed(
    ctx: BrowserContext,
    user_pk: str,
    pages: int | None = None,
    until_pks: set[str] | None = None,
    progress=None,
) -> list[MediaFresh]:
    """Newest-first grid fetch. With until_pks (our tracked post IDs), pages
    keep coming until a known post reappears — so a delete+new pair can never
    hide new posts in an unfetched gap. Capped at FEED_ANCHOR_PAGES so a
    huge unfollowed backlog cannot scroll forever. Without until_pks the old
    fixed-pages behaviour is kept."""
    if not user_pk.isdigit():
        raise IgError("bad user id")
    out: list[MediaFresh] = []
    max_id: str | None = None
    cap = pages or FEED_PAGES
    if until_pks:
        cap = min(cap, FEED_ANCHOR_PAGES) if pages else FEED_ANCHOR_PAGES
    for _ in range(cap):
        params: dict[str, str] = {"count": str(FEED_COUNT)}
        if max_id:
            params["max_id"] = max_id
        _, data = await _api_get(ctx, f"/api/v1/feed/user/{user_pk}/", params)
        items = (data or {}).get("items", []) if isinstance(data, dict) else []
        if not items:
            break
        anchored = False
        for it in items:
            m = _parse_feed_item(it) if isinstance(it, dict) else None
            if m:
                out.append(m)
                if until_pks and m.pk in until_pks:
                    anchored = True
        if anchored:
            break
        max_id = (data or {}).get("next_max_id") if isinstance(data, dict) else None
        if not max_id:
            break
        if progress is not None:
            try:
                progress(len(out))  # live "posts scanned n" on the Cycle page
            except Exception:
                pass
        from .human import pause as _hp3

        await _hp3("feed-page", 1.0, 3.0)  # human pause between pages
    return out


async def fetch_stories(ctx: BrowserContext, user_pk: str) -> list[MediaFresh]:
    if not user_pk.isdigit():
        raise IgError("bad user id")
    _, data = await _api_get(ctx, "/api/v1/feed/reels_media/", {"reel_ids": user_pk})
    reels = (data or {}).get("reels", {}) if isinstance(data, dict) else {}
    items = []
    if isinstance(reels, dict):
        for tray in reels.values():
            items.extend((tray or {}).get("items", []) or [])
    out: list[MediaFresh] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        pk = str(it.get("pk") or it.get("id") or "")
        if not valid_pk(pk):
            continue
        out.append(MediaFresh(
            pk=pk, kind="story", code="",
            caption="", taken_at=int(it.get("taken_at") or 0),
            image_url=_img_of(it),
        ))
    return out


async def fetch_following(ctx: BrowserContext, user_pk: str, beat=None) -> list[FollowFresh]:
    if not user_pk.isdigit():
        raise IgError("bad user id")
    # Human opens the list, looks around, then starts scrolling.
    from .human import pause as _hp4

    await _hp4("follow-open", 5.0, 10.0)
    out: list[FollowFresh] = []
    max_id: str | None = None
    empty_pages = 0
    for _ in range(FOLLOW_PAGES_MAX):
        params: dict[str, str] = {"count": str(FOLLOW_COUNT)}
        if max_id:
            params["max_id"] = max_id
        _, data = await _api_get(ctx, f"/api/v1/friendships/{user_pk}/following/", params)
        users = (data or {}).get("users", []) if isinstance(data, dict) else []
        if not users:
            # An empty page is not proof the list ended: throttled calls come
            # back empty with a 200 while thousands of names remain. Retry the
            # same cursor twice with a longer human gap, then accept it.
            empty_pages += 1
            if empty_pages <= 2:
                await asyncio.sleep(_human_gap() * 2)
                continue
            break
        empty_pages = 0
        for u in users:
            if not isinstance(u, dict):
                continue
            pk = str(u.get("pk") or "")
            uname = str(u.get("username") or "").lower()
            if valid_pk(pk) and valid_handle(uname):
                out.append(FollowFresh(
                    pk=pk, username=uname,
                    pic_url=str(u.get("profile_pic_url") or "")[:1000],
                ))
        max_id = (data or {}).get("next_max_id") if isinstance(data, dict) else None
        if not max_id:
            break
        if beat is not None:
            try:
                beat(len(out))  # per-page count → Cycle page shows "n/expected"
            except TypeError:
                beat()
            except Exception:
                pass
        await asyncio.sleep(_human_gap())
    return out
