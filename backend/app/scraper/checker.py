"""Step-3/4 orchestrator: one target check = fetch -> detect -> store.

check_one(monitor_name, target_username) -> summary string. NEVER raises:
every failure path returns a message and (for auth/rate) arms backoff so
the scheduler stops touching a sick session instead of hammering it.

Backoff policy:
- No saved session file  -> skip silently (login once via login_cli).
- IgAuthError           -> monitor "OTP needed", skip 2h, warn-log once.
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
            for ev in status_events(target.status, fresh):
                events.append((ev, _profile_link(fresh.username), ""))
            for ev in profile_events(prev, fresh, target.status):
                events.append((ev, _profile_link(fresh.username), ""))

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

            db.add(ProfileCheck(
                target_id=target.id, observed_username=fresh.username.lower(),
                bio=(fresh.bio or "")[:2000], pic_url=(fresh.pic_url or "")[:500],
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
                if monitor.status in ("Unverified", "Expiring"):
                    monitor.status = "Live"
            db.commit()
            _fail_count.pop(monitor_name, None)
            _backoff_until.pop(monitor_name, None)
            await release(monitor_name)
            return f"{tuname}: {len(events)} new event(s)" if events else f"{tuname}: checked · no changes"
        except IgAuthError:
            db.rollback()
            if monitor is not None:
                monitor.status = "OTP needed"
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
            db.rollback()
            _arm_backoff(monitor_name, 30)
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
            caption="Profile record. No media attached to this event.",
            link=_profile_link(tuname),
        ))
    target.last_check = _stamp()
    target.last_activity = "Account not found · renamed?"
    if monitor is not None:
        monitor.last_check = _stamp()
    db.commit()
    return f"{tuname}: not found (possibly renamed)"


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
    if need_feed:
        feed = await fetch_feed(ctx, fresh.uid)
        _feed_skip[target.id] = 0
    else:
        feed = await fetch_feed(ctx, fresh.uid, pages=1)
        _feed_skip[target.id] = skips + 1
    new_ev, upserts, missing, _ = media_events(feed_prev, [m for m in feed if m.kind != "story"], feed_baseline, now_epoch)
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
            media_url = saved
        events.append((ev, link, media_url))

    for m in upserts + story_up:
        row = by_pk.get(m.pk)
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

    # Following: fetch full list only when the count moved (cheap gate).
    # Count is approximate, so consecutive no-diff fetches earn a cooldown.
    last_links = db.query(FollowingLink).filter_by(target_id=target.id).all()
    tid = target.id
    cooled = _follow_cooldown_until.get(tid, 0.0) > time.time()
    if last_links and len([l for l in last_links if not l.removed]) != max(0, fresh.following) and not cooled:
        _park(db)  # following scroll can take minutes: free the connection
        live = await fetch_following(ctx, fresh.uid)
        _park(db)
        prev_map = {l.followed_pk: l.followed_username for l in last_links if not l.removed}
        fevs = following_events(prev_map, live, had_baseline=True)
        for ev in fevs:
            events.append((ev, _profile_link(ev.person), ""))
        if not fevs:
            _follow_nodiff[tid] = _follow_nodiff.get(tid, 0) + 1
            if _follow_nodiff[tid] >= 3:
                _follow_cooldown_until[tid] = time.time() + 3 * 3600
                _follow_nodiff[tid] = 0
        else:
            _follow_nodiff[tid] = 0
        live_map = {f.pk: f.username for f in live}
        for l in last_links:
            if l.followed_pk in live_map:
                l.removed = False
                l.followed_username = live_map[l.followed_pk]
                l.last_seen = _dt.now(_tz.utc)
            elif not l.removed:
                l.removed = True
        seen_pks = {l.followed_pk for l in last_links}
        for f in live:
            if f.pk not in seen_pks:
                db.add(FollowingLink(
                    target_id=target.id, followed_pk=f.pk, followed_username=f.username,
                ))
    elif not last_links:
        _park(db)
        live = await fetch_following(ctx, fresh.uid)
        _park(db)
        for f in live:  # first list is baseline: record, never alert
            db.add(FollowingLink(
                target_id=target.id, followed_pk=f.pk, followed_username=f.username,
            ))
