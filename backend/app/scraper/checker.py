"""Step-3/4 orchestrator: one target check = fetch -> detect -> store.

check_one(monitor_name, target_username) -> summary string. NEVER raises:
every failure path returns a message and (for auth/rate) arms backoff so
the scheduler stops touching a sick session instead of hammering it.

Backoff policy:
- No saved session file  -> skip silently (login once via login_cli).
- IgAuthError           -> monitor "Session expired", skip 2h, warn-log once.
- IgRateLimit           -> keep status, skip 30 min.
- 3 transient failures  -> skip 15 min.
- Success resets counters; Unverified/Expiring monitor flips to Live.
"""

from __future__ import annotations

import asyncio
import random
import time
from datetime import datetime

from .browser import session_file
from .detect import (
    DELETE_GRACE_MISSES,
    Event,
    FollowFresh,
    extract_photo_id,
    following_events,
    format_count,
    is_out_of_window,
    media_events,
    profile_events,
    status_events,
    valid_handle,
)
from .ig_client import (
    BASE,
    IgAuthError,
    IgError,
    IgNotFound,
    IgRateLimit,
    _safe_int,
    fetch_feed,
    fetch_following,
    fetch_profile,
    fetch_stories,
)
from .scheduler import IST

CHECK_TIMEOUT_SEC = 900  # following lists scroll 10-12s/page; room for ~3000
FEED_SWEEP_EVERY = 2  # full feed sweep every 2nd check: a same-cycle
# delete+new pair (net-zero count) can never hide longer than ~1h

_backoff_until: dict[str, float] = {}
_fail_count: dict[str, int] = {}
_feed_skip: dict[int, int] = {}
# Following count from IG is approximate: if full fetches repeatedly show
# no real diff, cool down list-fetching for a while (counts still watched).
_follow_cooldown_until: dict[int, float] = {}
_follow_nodiff: dict[int, int] = {}
# Mass removals (>5 at once) are usually a bad scroll, not a purge. They are
# believed only after TWO consecutive complete fetches show the exact same
# removals. Suspects live here between those two cycles (memory-only: after a
# restart the proof simply takes one extra cycle).
_follow_suspect: dict[int, set[str]] = {}
MASS_REMOVE_MIN = 6
# Complete list = scrolled to the end AND length within 2 of the expected
# profile count. Anything less is discarded: no baseline, no events, ever.
FOLLOW_COMPLETE_TOLERANCE = 2


def _following_list_complete(fetched_len: int, expected: int) -> bool:
    return fetched_len > 0 and fetched_len >= max(0, expected - FOLLOW_COMPLETE_TOLERANCE)


def backoff_active(monitor_name: str) -> bool:
    return _backoff_until.get(monitor_name, 0.0) > time.time()


def _arm_backoff(monitor_name: str, minutes: float) -> None:
    _backoff_until[monitor_name] = time.time() + minutes * 60


def _stamp() -> str:
    return datetime.now(IST).strftime("%d %b %H:%M")


def _profile_link(username: str) -> str:
    return f"{BASE}/{username.lower()}/"


def _media_link(kind: str, code: str, username: str) -> str:
    if code:
        return f"{BASE}/reel/{code}/" if kind == "reel" else f"{BASE}/p/{code}/"
    if kind == "story":
        return f"{BASE}/stories/{username.lower()}/"
    return _profile_link(username)


# Proven-login cache: a homepage probe runs at most once per 30 min per
# monitor (one cheap page load, not one per target).
_session_ok_until: dict[str, float] = {}
SESSION_PROBE_TTL = 1800


async def _probe_login_wall(ctx) -> bool | None:
    """Homepage login-state probe.

    True = logged-out wall showing (dead session, PROOF). False = logged in.
    None = inconclusive (page didn't render under throttle — allege nothing).
    """
    page = await ctx.new_page()
    try:
        await page.goto(f"{BASE}/", wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(4)
        body = await page.evaluate("() => (document.body.innerText || '').slice(0, 4000)")
        body = " ".join((body or "").split())
        if not body:
            return None
        lowered = body.lower()
        if "log into instagram" in lowered or "use another profile" in lowered:
            return True
        return False
    except Exception:
        return None
    finally:
        try:
            await page.close()
        except Exception:
            pass


async def _page_fallback(ctx, username: str) -> dict | None:
    """Light page scrape when the JSON API is 429-throttled.

    Returns dict(posts, followers, following, bio, is_private) or None. Page loads
    are cheaper than API bursts and still prove the session is alive.
    is_private is True when the page shows the "This profile is private"
    banner (same signal the user sees on instagram.com/<handle>/).
    """
    import re as _re

    page = await ctx.new_page()
    try:
        await page.goto(f"{BASE}/{username}/", wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(5)
        body = await page.evaluate("() => (document.body.innerText || '').slice(0, 4000)")
        body = " ".join((body or "").split())
        if not body:
            return None
        lowered = body.lower()
        # Login wall = the saved session is dead server-side (logged out /
        # profile-switcher screen). This is PROOF, not throttling: allege
        # auth-expired so the monitor status flips at once instead of
        # masquerading as "rate limited" forever.
        if "log into instagram" in lowered or "use another profile" in lowered:
            raise IgAuthError("Instagram session expired (login wall)")
        is_private = (
            "this profile is private" in lowered
            or "this account is private" in lowered
        )
        try:
            pic = await page.evaluate(
                "() => (document.querySelector('meta[property=\"og:image\"]') || {}).content || ''"
            )
        except Exception:
            pic = ""
        try:
            meta_desc = await page.evaluate(
                "() => (document.querySelector('meta[name=\"description\"]') || {}).content || ''"
            )
        except Exception:
            meta_desc = ""

        clean_bio = ""
        if "on Instagram:" in meta_desc:
            raw_b = meta_desc.split("on Instagram:", 1)[1].strip()
            if raw_b.startswith('"') and raw_b.endswith('"') and len(raw_b) >= 2:
                clean_bio = raw_b[1:-1].strip()
            else:
                clean_bio = raw_b.strip()
        m_posts = _re.search(r"([\d,]+)\s+posts", body)
        m_fol = _re.search(r"([\d,.KMB]+)\s+followers", body)
        m_fing = _re.search(r"([\d,]+)\s+following", body)
        if not (m_posts or m_fol):
            return None
        try:
            posts = int((m_posts.group(1) if m_posts else "0").replace(",", ""))
        except Exception:
            posts = 0
        expected_following = 0
        try:
            expected_following = int((m_fing.group(1) if m_fing else "0").replace(",", ""))
        except Exception:
            expected_following = 0

        following_list: list[str] = []
        try:
            clicked = await page.evaluate("""() => {
                const links = Array.from(document.querySelectorAll('header a'));
                const f = links.find(a => a.innerText && a.innerText.toLowerCase().includes('following'));
                if (f) { f.click(); return true; }
                return false;
            }""")
            if clicked:
                await asyncio.sleep(2.5)
                following_list = await page.evaluate("""async (expectedCount) => {
                    const dialog = document.querySelector('div[role="dialog"]');
                    if (!dialog) return [];

                    let scrollable = null;
                    const allDivs = Array.from(dialog.querySelectorAll('*'));
                    for (const d of allDivs) {
                        const style = window.getComputedStyle(d);
                        if ((style.overflowY === 'auto' || style.overflowY === 'scroll') && d.scrollHeight > d.clientHeight + 20) {
                            scrollable = d;
                            break;
                        }
                    }
                    if (!scrollable) {
                        for (const d of allDivs) {
                            if (d.scrollHeight > d.clientHeight + 40 && d.clientHeight > 100) {
                                scrollable = d;
                                break;
                            }
                        }
                    }
                    if (!scrollable) scrollable = dialog;

                    const collected = new Set();
                    let stalledCount = 0;

                    const collect = () => {
                        const suggestedEl = Array.from(dialog.querySelectorAll('*')).find(el => {
                            const txt = (el.innerText || '').trim();
                            return txt === 'Suggested for you' || txt === 'Suggestions for you' || txt === 'Suggested';
                        });

                        const anchors = Array.from(dialog.querySelectorAll('a'))
                            .filter(a => a.href && a.href.startsWith('https://www.instagram.com/') && !a.href.includes('/explore/') && !a.href.includes('#'));

                        for (const a of anchors) {
                            if (suggestedEl && (suggestedEl.compareDocumentPosition(a) & Node.DOCUMENT_POSITION_FOLLOWING)) {
                                continue;
                            }
                            const u = a.href.replace('https://www.instagram.com/', '').replace(/\\//g, '').trim().toLowerCase();
                            if (u && !u.includes('?') && !u.includes('direct') && !u.includes('stories')) {
                                collected.add(u);
                            }
                        }
                    };

                    collect();
                    let prevSize = collected.size;
                    const targetCount = expectedCount > 0 ? expectedCount : 2000;
                    const maxRounds = Math.max(60, Math.ceil(targetCount / 4) + 30);

                    for (let i = 0; i < maxRounds; i++) {
                        if (expectedCount > 0 && collected.size >= expectedCount) {
                            break;
                        }

                        scrollable.scrollTop = scrollable.scrollHeight;
                        scrollable.dispatchEvent(new Event('scroll', { bubbles: true }));

                        const links = dialog.querySelectorAll('a[href*="instagram.com/"]');
                        if (links.length > 0) {
                            links[links.length - 1].scrollIntoView({ block: 'end' });
                        }

                        await new Promise(r => setTimeout(r, 2000));
                        collect();

                        if (collected.size === prevSize) {
                            stalledCount++;
                            await new Promise(r => setTimeout(r, 2000));
                            collect();
                            if (collected.size === prevSize) {
                                if (stalledCount >= 12) {
                                    break;
                                }
                            } else {
                                stalledCount = 0;
                                prevSize = collected.size;
                            }
                        } else {
                            stalledCount = 0;
                            prevSize = collected.size;
                        }
                    }
                    return Array.from(collected);
                }""", expected_following)
                await page.keyboard.press("Escape")
        except Exception:
            pass

        if expected_following > 0 and len(following_list) > expected_following:
            following_list = following_list[:expected_following]

        grid_posts = []
        try:
            grid_posts = await page.evaluate("""() => {
                const anchors = Array.from(document.querySelectorAll('a[href*="/p/"], a[href*="/reel/"]'));
                return anchors.slice(0, 9).map(a => {
                    const img = a.querySelector('img');
                    return {
                        link: a.href,
                        img_src: img ? img.src : '',
                        alt: img ? (img.alt || '') : '',
                        is_reel: a.href.includes('/reel/')
                    };
                });
            }""")
        except Exception:
            pass

        return {
            "posts": posts,
            "followers": m_fol.group(1) if m_fol else "—",
            "following": m_fing.group(1) if m_fing else "—",
            "bio": clean_bio[:500],
            "pic": (pic or "")[:1000],
            "following_list": following_list,
            "grid_posts": grid_posts,
            "is_private": is_private,
        }
    except Exception:
        return None
    finally:
        try:
            await page.close()
        except Exception:
            pass


async def check_one(monitor_name: str, target_username: str) -> str:
    try:
        return await asyncio.wait_for(
            _check_inner(monitor_name, target_username), timeout=CHECK_TIMEOUT_SEC
        )
    except asyncio.TimeoutError:
        _note_fail(monitor_name, transient=True)
        return f"{target_username}: timeout after {CHECK_TIMEOUT_SEC}s"
    except Exception as exc:  # noqa: BLE001 — scheduler must never crash
        _note_fail(monitor_name, transient=True)
        return f"{target_username}: error {type(exc).__name__}"


def _note_fail(monitor_name: str, transient: bool = False) -> None:
    if transient:
        _fail_count[monitor_name] = _fail_count.get(monitor_name, 0) + 1
        if _fail_count[monitor_name] >= 3:
            _arm_backoff(monitor_name, 15)


async def _check_inner(monitor_name: str, target_username: str) -> str:
    from ..db import SessionLocal
    from ..models import AppLog, Detection, FollowingLink, MediaItem, Monitor, ProfileCheck, Target

    tuname = target_username.strip().lower()
    if not valid_handle(tuname):
        return f"{tuname}: invalid username, skipped"

    db = SessionLocal()
    try:
        target = db.query(Target).filter_by(username=tuname).first()
        if target is None:
            return f"{tuname}: not in watchlist, skipped"
        monitor = db.query(Monitor).filter_by(name=monitor_name).first()

        # Fast path: never logged in -> no network at all.
        if not session_file(monitor_name).exists():
            target.last_check = _stamp()
            target.last_activity = "Waiting for monitor login"
            db.commit()
            return f"{tuname}: skipped (no saved session)"

        from .pool import acquire, release

        try:
            ctx = await acquire(monitor_name)
            # Dead sessions must flip status at once — API 429s mask the
            # logout, so prove login with one cheap homepage probe (cached
            # 30 min per monitor) before burning API calls.
            if _session_ok_until.get(monitor_name, 0.0) < time.time():
                wall = await _probe_login_wall(ctx)
                if wall:
                    raise IgAuthError("Instagram session expired (login wall)")
                if wall is False:
                    _session_ok_until[monitor_name] = time.time() + SESSION_PROBE_TTL
            try:
                fresh = await fetch_profile(ctx, tuname)
            except IgNotFound:
                return _mark_missing(db, target, monitor, monitor_name, tuname)
            if not fresh.uid:
                return f"{tuname}: empty profile response"
            events: list[tuple[Event, str, str]] = []  # (event, link, media_url)

            prev_row = (
                db.query(ProfileCheck)
                .filter_by(target_id=target.id)
                .order_by(ProfileCheck.checked_at.desc())
                .first()
            )
            prev = (
                {"bio": prev_row.bio, "pic_url": prev_row.pic_url}
                if prev_row else None
            )
            # Status flips carry the last-known DP so the Activity card never
            # goes blank for private/missing accounts.
            last_avatar = target.avatar_url or ""
            for ev in status_events(target.status, fresh):
                events.append((ev, _profile_link(fresh.username), last_avatar))
            for ev in profile_events(prev, fresh, target.status):
                pic_url = fresh.pic_url if "photo" in ev.detail.lower() else ""
                events.append((ev, _profile_link(fresh.username), pic_url))

            target.status = "private" if fresh.is_private else "active"
            if not fresh.is_private:
                await _check_feed(db, target, monitor_name, fresh, ctx, events)
            else:
                target.posts, target.followers, target.following = 0, "—", "—"

            if target.status == "active":
                target.posts = fresh.media_count
                target.followers = format_count(fresh.followers)
                target.following = format_count(fresh.following)
                target.bio = (fresh.bio or "")[:500]
                if fresh.pic_url:
                    target.avatar_url = fresh.pic_url[:1000]

            db.add(ProfileCheck(
                target_id=target.id, observed_username=fresh.username.lower(),
                bio=(fresh.bio or "")[:2000], pic_url=(fresh.pic_url or "")[:1000],
                followers=max(0, fresh.followers), following=max(0, fresh.following),
                media_count=max(0, fresh.media_count),
            ))

            for ev, link, media_url in events:
                db.add(Detection(
                    account=tuname, type=ev.type, detail=ev.detail[:500],
                    caption=(ev.caption or "")[:1000], link=link,
                    media_url=media_url or "", person=(ev.person or "")[:128],
                    old_text=(ev.old or "")[:1000], new_text=(ev.new or "")[:1000],
                ))
            db.flush()

            target.last_check = _stamp()
            target.last_activity = (
                "; ".join(e[0].detail for e in events[:2])[:255]
                if events else "Checked · no changes"
            )
            if monitor is not None:
                monitor.last_check = _stamp()
                # A check that SUCCEEDS proves the session works — heal any
                # login-related status (else a revived session stays red and
                # the scheduler keeps skipping it forever).
                if monitor.status in ("Unverified", "Expiring", "Session expired", "OTP needed"):
                    monitor.status = "Live"
            db.commit()
            _fail_count.pop(monitor_name, None)
            _backoff_until.pop(monitor_name, None)
            await release(monitor_name)
            return f"{tuname}: {len(events)} new event(s)" if events else f"{tuname}: checked · no changes"
        except IgAuthError:
            db.rollback()
            if monitor is not None:
                monitor.status = "Session expired"
                monitor.last_check = _stamp()
            db.add(AppLog(tone="warn", message=f"{monitor_name} session expired · re-login needed"[:500]))
            db.commit()
            _arm_backoff(monitor_name, 120)
            try:
                await release(monitor_name)
            except Exception:
                pass
            return f"{tuname}: session expired, backoff 2h"
        except IgRateLimit:
            # API throttled but page loads may still work: try light fallback
            # so auto cycles show data instead of endless 0-target runs.
            try:
                fb = await _page_fallback(ctx, tuname)
            except IgAuthError:
                raise  # proven dead session: must reach the handler below,
                # not dissolve into "rate limited"
            except Exception:
                fb = None
            if fb:
                try:
                    events_list: list[str] = []

                    # 0. Private/public status sync (page banner is the same
                    # signal the user sees: "This profile is private").
                    # The normal API path does this via fresh.is_private;
                    # the fallback never did, so private accounts stayed
                    # "active" forever after a 429-throttled cycle.
                    fb_private = bool(fb.get("is_private"))
                    if fb_private and target.status == "active":
                        target.status = "private"
                        db.add(Detection(
                            account=tuname,
                            type="Username watch",
                            detail="Account turned private",
                            caption="Last known profile photo shown.",
                            link=_profile_link(tuname),
                            media_url=(target.avatar_url or "")[:1000],
                        ))
                        events_list.append("Account turned private")
                    elif not fb_private and target.status == "private":
                        target.status = "active"
                        db.add(Detection(
                            account=tuname,
                            type="Username watch",
                            detail="Account turned public again",
                            caption="Last known profile photo shown.",
                            link=_profile_link(tuname),
                            media_url=(target.avatar_url or "")[:1000],
                        ))
                        events_list.append("Account turned public again")

                    # 1. Profile Photo Change Detection (Bio tracking disabled per user request)
                    curr_pic = fb.get("pic") or ""
                    prev_pic = target.avatar_url or ""
                    if prev_pic and curr_pic:
                        prev_id = extract_photo_id(prev_pic)
                        curr_id = extract_photo_id(curr_pic)
                        if prev_id and curr_id and prev_id != curr_id:
                            saved_avatar = ""
                            if ctx:
                                try:
                                    import re as _re
                                    from .media_store import save_image
                                    clean_id = _re.sub(r'[^0-9A-Za-z_]', '', curr_id)[:30]
                                    saved = await save_image(ctx.request, curr_pic, f"avatar_{tuname}_{clean_id}")
                                    if saved:
                                        saved_avatar = f"/media/{saved}"
                                except Exception:
                                    pass
                            target.avatar_url = curr_pic
                            db.add(Detection(
                                account=tuname,
                                type="Profile update",
                                detail="Profile photo changed",
                                caption="New profile photo detected. Old photo saved for comparison.",
                                link=_profile_link(tuname),
                                media_url=(saved_avatar or curr_pic)[:1000],
                                old_text=prev_pic[:1000],
                                new_text=(saved_avatar or curr_pic)[:1000],
                            ))
                            events_list.append("Photo changed")

                    # 3. Grid Code Comparison (page fallback).
                    # NEVER count-diff: the count wobbles (private resets,
                    # API-vs-page mismatch, pinned reorder) and grid[0] is
                    # usually a pinned old post — that combo invents "new"
                    # reels out of 32-week-old pins. ONE event PER unseen
                    # shortcode, each with its own link. No baseline here:
                    # with zero tracked rows the 9-item grid can't become
                    # truth — the API feed path owns the first baseline.
                    # Deletions are API-path only (grace misses).
                    curr_posts = fb.get("posts") or 0
                    grid_posts = fb.get("grid_posts") or []
                    try:
                        import re as _re2
                        _known_codes = {
                            (m.shortcode or "").strip()
                            for m in db.query(MediaItem).filter_by(target_id=target.id).all()
                            if (m.shortcode or "").strip()
                        }
                        _has_rows = db.query(MediaItem).filter_by(target_id=target.id).count() > 0
                        _grid = []
                        _seen_codes = set()
                        for g in grid_posts:
                            _link = (g.get("link") or "").strip()
                            _m = _re2.search(r"/(?:p|reel)/([A-Za-z0-9_-]+)", _link)
                            if not _m:
                                continue
                            _code = _m.group(1)
                            if _code in _seen_codes:
                                continue
                            _seen_codes.add(_code)
                            _grid.append((
                                _code, _link, (g.get("img_src") or ""),
                                (g.get("alt") or ""), bool(g.get("is_reel")) or ("/reel/" in _link),
                            ))
                        if _has_rows:
                            from .media_store import save_image as _save_img
                            for _code, _link, _img, _cap, _is_reel in _grid:
                                if _code in _known_codes:
                                    continue
                                _saved = ""
                                if _img and ctx:
                                    try:
                                        _s = await _save_img(ctx.request, _img, f"code_{_code}")
                                        if _s:
                                            _saved = f"/media/{_s}"
                                    except Exception:
                                        pass
                                db.add(Detection(
                                    account=tuname,
                                    type="New reel" if _is_reel else "New post",
                                    detail=f"New {'reel' if _is_reel else 'post'} published · {_code[:16]}",
                                    caption=(_cap or "New post detected on profile grid.")[:2000],
                                    link=_link,
                                    media_url=(_saved or _img)[:1000],
                                ))
                                db.add(MediaItem(
                                    target_id=target.id, media_pk=f"code_{_code}",
                                    kind="reel" if _is_reel else "post",
                                    shortcode=_code, permalink=_link,
                                    caption=(_cap or "")[:2000], image_url=(_img or "")[:500],
                                ))
                                _known_codes.add(_code)
                                events_list.append(f"1 new {'reel' if _is_reel else 'post'}")
                    except Exception:
                        pass

                    # 4. Following List Changes — STRICT: same rules as the API
                    # path. Count first, scroll to the very end, store the
                    # usernames; compare full new list vs full old list, and
                    # never allege from a partial scroll.
                    fresh_following = fb.get("following_list") or []
                    if fresh_following:
                        last_links = db.query(FollowingLink).filter_by(target_id=target.id).all()
                        active_links = [l for l in last_links if not l.removed]
                        try:
                            total_fing = int(str(fb.get("following") or "0").replace(",", ""))
                        except Exception:
                            total_fing = 0

                        if not _following_list_complete(len(fresh_following), total_fing):
                            # Partial scroll: fiction risk. Save nothing, fire
                            # nothing, cool down, retry next cycle.
                            _follow_cooldown_until[target.id] = time.time() + 3600
                            _follow_suspect.pop(target.id, None)
                        else:
                            fresh_users: dict[str, str] = {}
                            for u in fresh_following:
                                if valid_handle(u):
                                    fresh_users.setdefault(u.lower(), u)
                            if not active_links:
                                # First complete list ever: baseline only.
                                for k, u in fresh_users.items():
                                    db.add(FollowingLink(target_id=target.id, followed_pk=k, followed_username=u))
                            else:
                                prev_map = {l.followed_username.lower(): l for l in active_links}
                                gone = [l for k, l in prev_map.items() if k not in fresh_users]
                                came = [u for k, u in fresh_users.items() if k not in prev_map]
                                fire_gone = True
                                if len(gone) >= MASS_REMOVE_MIN:
                                    if _follow_suspect.get(target.id) == {k for k in prev_map if k not in fresh_users}:
                                        _follow_suspect.pop(target.id, None)
                                    else:
                                        _follow_suspect[target.id] = {k for k in prev_map if k not in fresh_users}
                                        fire_gone = False
                                else:
                                    _follow_suspect.pop(target.id, None)
                                for u in came:
                                    db.add(Detection(
                                        account=tuname,
                                        type="Following change",
                                        detail=f"Followed · {u}",
                                        caption=f"Started following {u}.",
                                        link=_profile_link(u),
                                        person=u,
                                        media_url=await _person_pic(ctx, u),
                                    ))
                                    events_list.append(f"Followed {u}")
                                if fire_gone:
                                    for l in gone:
                                        l.removed = True
                                        dpic = (l.pic_url or "") or await _person_pic(ctx, l.followed_username)
                                        if dpic and not l.pic_url:
                                            l.pic_url = dpic[:1000]
                                        db.add(Detection(
                                            account=tuname,
                                            type="Following change",
                                            detail=f"Unfollowed · {l.followed_username}",
                                            caption=f"Unfollowed {l.followed_username}.",
                                            link=_profile_link(l.followed_username),
                                            person=l.followed_username,
                                            media_url=(dpic or "")[:1000],
                                        ))
                                        events_list.append(f"Unfollowed {l.followed_username}")
                                # Sync FollowingLink table by handle
                                for l in last_links:
                                    if (l.followed_username or "").lower() in fresh_users:
                                        l.removed = False
                                have = {(l.followed_username or "").lower() for l in last_links}
                                for k, u in fresh_users.items():
                                    if k not in have:
                                        db.add(FollowingLink(target_id=target.id, followed_pk=k, followed_username=u))

                    target.last_check = _stamp()
                    target.last_activity = (
                        "; ".join(events_list[:2]) if events_list else f"Auto page scrape: {fb['followers']} followers"
                    )
                    target.followers = fb["followers"]
                    target.following = fb["following"]
                    if fb["posts"]:
                        target.posts = fb["posts"]
                    if fb.get("bio"):
                        target.bio = fb["bio"][:500]
                    if fb.get("pic"):
                        target.avatar_url = fb["pic"][:1000]
                    if monitor is not None:
                        monitor.last_check = _stamp()
                        if monitor.status in ("Unverified", "Expiring"):
                            monitor.status = "Live"
                    db.commit()
                except Exception:
                    db.rollback()
                _fail_count.pop(monitor_name, None)
                try:
                    await release(monitor_name)
                except Exception:
                    pass
                return f"{tuname}: auto page scrape ({fb['followers']} followers)"
            db.rollback()
            _arm_backoff(monitor_name, 30)
            try:
                await release(monitor_name)
            except Exception:
                pass
            return f"{tuname}: rate limited, backoff 30min"
        except (IgError, Exception) as exc:
            db.rollback()
            _note_fail(monitor_name, transient=True)
            return f"{tuname}: {type(exc).__name__}"
    finally:
        db.close()


def _park(db) -> None:
    """Release the pooled DB connection during long human pauses.

    A check sleeps 30-60s before stories and can scroll a following list for
    minutes. Holding a transaction open across those sleeps pins one of 15
    pooled connections per in-flight monitor; 10 monitors x pauses would
    starve the whole API. Commit (nothing pending here — the caller writes
    later) so the connection goes back to the pool immediately.
    """
    try:
        db.commit()
    except Exception:
        db.rollback()


def _mark_missing(db, target, monitor, monitor_name: str, tuname: str) -> str:
    from ..models import Detection

    if target.status != "not_found":
        target.status = "not_found"
        db.add(Detection(
            account=tuname, type="Username watch",
            detail="Account not found · possibly renamed",
            caption="Last known profile photo shown.",
            link=_profile_link(tuname),
            media_url=(target.avatar_url or "")[:1000],
        ))
    target.last_check = _stamp()
    target.last_activity = "Account not found · renamed?"
    if monitor is not None:
        monitor.last_check = _stamp()
    db.commit()
    return f"{tuname}: not found (possibly renamed)"


async def _person_pic(ctx, username: str) -> str:
    """Best-effort DP of a non-target person (open their profile, take photo).

    Never raises and never arms backoff: a stranger's fetch failing must not
    disturb the monitor's own status. Empty string on any failure.
    """
    try:
        from .ig_client import fetch_profile

        p = await fetch_profile(ctx, (username or "").strip().lower())
        await asyncio.sleep(random.uniform(1, 2))  # gentle: diffs can burst
        return (p.pic_url or "")[:1000]
    except Exception:
        return ""


async def _check_feed(db, target, monitor_name: str, fresh, ctx, events: list) -> None:
    """Stories, then posts, then following diff. Appends (event, link, media_url)."""
    from datetime import datetime as _dt
    from datetime import timezone as _tz

    from ..models import FollowingLink, MediaItem
    from .media_store import save_image

    now_epoch = int(_dt.now(_tz.utc).timestamp())
    _park(db)
    rows = db.query(MediaItem).filter_by(target_id=target.id).all()
    prev = {
        r.media_pk: {
            "kind": r.kind, "miss_count": r.miss_count, "deleted": r.deleted,
            "taken_at": r.taken_at, "caption": r.caption, "permalink": r.permalink,
            "shortcode": r.shortcode,
        }
        for r in rows
    }
    by_pk = {r.media_pk: r for r in rows}

    # Human order: profile (done by caller) -> stories -> scroll down -> posts.
    # Never profile-open -> instant-anything like a bot. Sleeps hold no slot
    # AND no DB connection.
    _park(db)
    await asyncio.sleep(random.uniform(30, 60))
    stories = await fetch_stories(ctx, fresh.uid)
    story_prev = {k: v for k, v in prev.items() if v["kind"] == "story"}
    story_baseline = db.query(ProfileCheck).filter_by(target_id=target.id).count() == 0 and not story_prev
    story_ev, story_up, story_missing, pruned = media_events(story_prev, stories, story_baseline, now_epoch)

    # Scroll down to the grid, then look at recent posts.
    await asyncio.sleep(random.uniform(5, 10))
    _park(db)
    feed_prev = {k: v for k, v in prev.items() if v["kind"] in ("post", "reel")}
    feed_baseline = not any(v["kind"] in ("post", "reel") for v in prev.values())
    # Feed gate: deep fetch only when the post count moved (up OR down — a
    # drop can hide deletions), plus a full sweep every FEED_SWEEP_EVERY
    # checks so a same-cycle delete+new pair hides at most ~1h. Otherwise
    # only the first page (recent posts) is compared — enough to spot
    # anything new, light on load, and miss-counting stays off.
    # Anchor mode: pages continue until one of OUR tracked posts reappears,
    # so everything after our last-known post is always seen — a deletion
    # can never hide newer posts in an unfetched gap.
    last_count = (
        db.query(ProfileCheck.media_count)
        .filter_by(target_id=target.id)
        .order_by(ProfileCheck.checked_at.desc())
        .first()
    )
    last_count = last_count[0] if last_count else None
    skips = _feed_skip.get(target.id, 0)
    need_feed = (
        feed_baseline or last_count is None
        or fresh.media_count != last_count
        or skips >= FEED_SWEEP_EVERY - 1
    )
    anchor = set(feed_prev.keys()) or None
    if need_feed:
        feed = await fetch_feed(ctx, fresh.uid, until_pks=anchor)
        _feed_skip[target.id] = 0
    else:
        feed = await fetch_feed(ctx, fresh.uid, pages=1, until_pks=anchor)
        _feed_skip[target.id] = skips + 1
    new_ev, upserts, missing, _ = media_events(feed_prev, [m for m in feed if m.kind != "story"], feed_baseline, now_epoch)
    # Convergence with the page-fallback path: it tracks posts by shortcode
    # (media_pk "code_<shortcode>") while the API keys by numeric pk. A post
    # the fallback already reported must not alert again here — and its row
    # is adopted under the real numeric pk instead of duplicating.
    code_to_row = {}
    for r in rows:
        if r.shortcode:
            code_to_row.setdefault(r.shortcode, r)
    if code_to_row:
        new_ev = [
            ev for ev in new_ev
            if not (ev.code and ev.code in code_to_row and ev.media_pk not in feed_prev)
        ]
    if not need_feed:
        missing = []  # shallow peek: new posts only, never miss-count
    # Window floor: a tracked post older than the oldest fetched item has
    # slid out of the fetched pages — that is NOT a deletion. Without this,
    # every busy account would raise false Deleted alerts within days.
    window_floor = min((m.taken_at for m in feed if m.taken_at), default=0)
    window_trustworthy = bool(feed) or fresh.media_count == 0

    for ev in list(new_ev) + list(story_ev):
        link = _media_link(
            "reel" if ev.type == "New reel" else ("story" if ev.type == "New story" else "post"),
            ev.code, fresh.username,
        )
        media_url = ""
        if ev.type in ("New post", "New reel"):
            src = next((m.image_url for m in upserts + story_up if m.pk == ev.media_pk), "")
            saved = await save_image(ctx.request, src, ev.media_pk or "")
            media_url = f"/media/{saved}" if saved else src
        events.append((ev, link, media_url))

    for m in upserts + story_up:
        row = by_pk.get(m.pk)
        if row is None and m.code and m.code in code_to_row:
            row = code_to_row[m.code]  # fallback-tracked: adopt the real numeric pk
            row.media_pk = m.pk
            row.kind = m.kind
            row.permalink = _media_link(m.kind, m.code, fresh.username)
            row.taken_at = m.taken_at or row.taken_at
            by_pk[m.pk] = row
        if row is None:
            db.add(MediaItem(
                target_id=target.id, media_pk=m.pk, kind=m.kind,
                shortcode=m.code, permalink=_media_link(m.kind, m.code, fresh.username),
                caption=m.caption[:2000], image_url=m.image_url[:500],
            ))
        else:
            row.last_seen = _dt.now(_tz.utc)
            row.miss_count = 0
            if m.image_url and not row.image_url:
                row.image_url = m.image_url[:500]

    for pk in missing:
        row = by_pk.get(pk)
        if row is None or row.deleted or not window_trustworthy:
            continue
        if window_floor and is_out_of_window(row.taken_at, window_floor):
            continue  # out of fetched window, not deleted
        row.miss_count = (row.miss_count or 0) + 1
    for pk in missing:
        info = prev.get(pk, {})
        row = by_pk.get(pk)
        if row is None or row.deleted or info.get("kind") not in ("post", "reel"):
            continue
        if (row.miss_count or 0) < DELETE_GRACE_MISSES:
            continue
        row.deleted = True
        ev = Event(
            type="Deleted",
            detail=f"1 {row.kind} removed from grid · ID {row.media_pk.split('_')[0][:12]}",
            caption=(row.caption or "Saved copy of the removed post caption for reference.")[:1000],
        )
        link = row.permalink or _profile_link(fresh.username)
        events.append((ev, link, row.local_path or ""))

    for pk in pruned + [pk for pk in story_missing if pk in by_pk and by_pk[pk].kind == "story"]:
        row = by_pk.get(pk)
        if row is not None and row.kind == "story":
            db.delete(row)

    # Following: STRICT protocol. The profile count only decides WHETHER to
    # scroll; a scrolled list is used only when COMPLETE (end reached, length
    # within 2 of the expected count). Partial scrolls store nothing and
    # allege nothing — they just cool down and retry next cycle.
    last_links = db.query(FollowingLink).filter_by(target_id=target.id).all()
    tid = target.id
    active = [l for l in last_links if not l.removed]
    cooled = _follow_cooldown_until.get(tid, 0.0) > time.time()
    expected = max(0, fresh.following)
    if active and len(active) != expected and not cooled:
        _park(db)  # following scroll can take minutes: free the connection
        live = await fetch_following(ctx, fresh.uid)
        _park(db)
        if not _following_list_complete(len(live), expected):
            # Incomplete scroll: any diff would be fiction. Save nothing,
            # fire nothing, try again later.
            _follow_cooldown_until[tid] = time.time() + 3600
            _follow_suspect.pop(tid, None)
        else:
            prev_users = {l.followed_username.lower(): l.followed_username for l in active}
            prev_pic = {l.followed_username.lower(): (l.pic_url or "") for l in active}
            fevs = following_events(prev_users, live, had_baseline=True)
            removals = [e for e in fevs if e.detail.startswith("Unfollowed")]
            if len(removals) >= MASS_REMOVE_MIN:
                # Mass removal: believe it only if the exact same set shows
                # up on the NEXT complete fetch too. Otherwise stay silent.
                if _follow_suspect.get(tid) == {e.person.lower() for e in removals}:
                    _follow_suspect.pop(tid, None)
                else:
                    _follow_suspect[tid] = {e.person.lower() for e in removals}
                    fevs = [e for e in fevs if e.detail.startswith("Followed")]
            else:
                _follow_suspect.pop(tid, None)
            fetched_pic: dict[str, str] = {}
            for ev in fevs:
                pic = ev.pic_url or prev_pic.get((ev.person or "").lower(), "")
                if not pic and ev.person:
                    # Go open their profile and bring the DP. Failure = blank,
                    # never disturbs this check.
                    pic = await _person_pic(ctx, ev.person)
                    if pic:
                        fetched_pic[(ev.person or "").lower()] = pic
                events.append((ev, _profile_link(ev.person), pic))
            if not fevs:
                _follow_nodiff[tid] = _follow_nodiff.get(tid, 0) + 1
                if _follow_nodiff[tid] >= 3:
                    _follow_cooldown_until[tid] = time.time() + 3 * 3600
                    _follow_nodiff[tid] = 0
            else:
                _follow_nodiff[tid] = 0
            live_by_user: dict[str, FollowFresh] = {}
            for f in live:
                if valid_handle(f.username):
                    live_by_user.setdefault(f.username.lower(), f)
            for l in last_links:
                key = (l.followed_username or "").lower()
                f = live_by_user.get(key)
                if f is not None:
                    l.removed = False
                    l.followed_username = f.username
                    if f.pk.isdigit():
                        l.followed_pk = f.pk
                    if f.pic_url:
                        l.pic_url = f.pic_url[:1000]
                    l.last_seen = _dt.now(_tz.utc)
            if any(e.detail.startswith("Unfollowed") for e in fevs):
                # Removals reach fevs only when confirmed (small diff, or a
                # mass diff repeating identically on two complete fetches).
                # A suspect cycle fires nothing and therefore stores nothing.
                fresh_users = set(live_by_user)
                for l in last_links:
                    if (l.followed_username or "").lower() not in fresh_users and not l.removed:
                        l.removed = True
                        fp = fetched_pic.get((l.followed_username or "").lower(), "")
                        if fp and not l.pic_url:
                            l.pic_url = fp[:1000]
            known_users = {(l.followed_username or "").lower() for l in last_links}
            for uname, f in live_by_user.items():
                if uname not in known_users:
                    db.add(FollowingLink(
                        target_id=target.id, followed_pk=f.pk if f.pk.isdigit() else uname,
                        followed_username=f.username, pic_url=(f.pic_url or "")[:1000],
                    ))
    elif not last_links:
        # No baseline yet: fetch, but store it ONLY if complete. Otherwise
        # cool down and retry — a partial first list must never become truth.
        _park(db)
        live = await fetch_following(ctx, fresh.uid)
        _park(db)
        if _following_list_complete(len(live), expected):
            for f in live:  # first complete list is baseline: record, never alert
                if not valid_handle(f.username):
                    continue
                db.add(FollowingLink(
                    target_id=target.id, followed_pk=f.pk if f.pk.isdigit() else f.username.lower(),
                    followed_username=f.username, pic_url=(f.pic_url or "")[:1000],
                ))
        else:
            _follow_cooldown_until[tid] = time.time() + 3600
