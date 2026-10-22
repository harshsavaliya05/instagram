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
import json
import random
import re
import time
from datetime import datetime, timedelta, timezone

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
    parse_count,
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

CHECK_TIMEOUT_SEC = 12600  # one target: the following dialog returns 12
# names per page and every page rests 30-45s, so a 2000-follow list needs
# ~2-2.5h of human-paced capture; the next cycle is pushed while it runs.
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
# Complete list = scrolled to the very end AND length reaching the real
# profile count. Expected must be a genuine count (>0): with no count there
# is no verdict — never baseline, never fire, ever. Zero tolerance: even one
# missing user invents an unfollow, so a short list is always discarded.
def _following_list_complete(fetched_len: int, expected: int) -> bool:
    return expected > 0 and fetched_len >= expected


def _progress_beat(beat, monitor_name: str, target_username: str, expected: int):
    """Wrap the worker's heartbeat so the Cycle page sees live digits:

    every following-list page updates STATUS.following_progress with
    {"monitor", "target", "fetched", "expected"} — "855/2010" readout.
    """
    def wrapped(fetched=None):
        if beat is not None:
            beat()
        if fetched is None:
            return
        try:
            from .scheduler import STATUS
            _exp = int(expected or 0)
            _got = int(fetched)
            STATUS.following_progress = {
                "monitor": monitor_name,
                "target": target_username,
                "fetched": _got,
                "expected": _exp,
                "pct": int(_got * 100 / _exp) if _exp else 0,
                "stalled": False,
            }
            STATUS.phase_detail[monitor_name] = f"following list {_got}/{_exp}"
        except Exception:
            pass
    return wrapped


def _publish_save(monitor_name: str, target_username: str, saved: int, expected: int) -> None:
    """Record a REAL save so the Cycle page can show it.

    Digits only ever move while the list is being collected; without an
    explicit "saved" line the admin cannot tell whether the pages actually hit
    the database. Called after a successful commit, never before.
    """
    try:
        from .scheduler import STATUS as _ST

        _exp = int(expected or 0)
        rec = {
            "monitor": monitor_name,
            "target": target_username,
            "saved": int(saved),
            "expected": _exp,
            "pct": int(saved * 100 / _exp) if _exp else 0,
            "hidden": max(0, _exp - int(saved)),
            "at": datetime.now(IST).strftime("%H:%M"),
        }
        _ST.following_saved = rec
        keep = [
            r for r in getattr(_ST, "following_saves", [])
            if r.get("target") != target_username
        ]
        _ST.following_saves = ([rec] + keep)[:4]
    except Exception:
        pass


def _set_phase(monitor_name: str, name: str) -> None:
    """Broadcast this monitor's check stage so the Cycle page can label the
    wait: profile → posts → following. Never raises — purely informational."""
    try:
        import time as _t

        from .scheduler import STATUS
        # Only a NEW phase resets the stopwatch. Re-setting the same phase
        # (the scroll loop does that every chunk) must not restart it, or the
        # page shows a 1-minute stopwatch forever on a 20-minute scroll.
        if STATUS.phases.get(monitor_name) != name or not STATUS.phase_since.get(monitor_name):
            STATUS.phase_since[monitor_name] = _t.time()
            STATUS.phase_detail[monitor_name] = ""
        STATUS.phases[monitor_name] = name
        STATUS.phase = name
    except Exception:
        pass


def _set_detail(monitor_name: str, text: str) -> None:
    """Live digits for the current stage, e.g. 'posts scanned 139'."""
    try:
        from .scheduler import STATUS
        STATUS.phase_detail[monitor_name] = text
    except Exception:
        pass


def _short(n) -> str:
    """12345 -> 12.3k, 1200000 -> 1.2m — dashboard-style readout."""
    try:
        n = int(n)
    except Exception:
        return "—"
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}m".replace(".0m", "m")
    if n >= 10_000:
        return f"{n / 1_000:.1f}k".replace(".0k", "k")
    return f"{n:,}"


def _file_name(path) -> str:
    """'/media/abc.webp' | 'abc.webp' | 'https://host/media/abc.webp' -> 'abc.webp'.

    Only the final path component is ever used, and anything with a '..' is
    rejected, so a value from the database can never escape the media folder.
    """
    if not path:
        return ""
    name = str(path).split("?")[0].rstrip("/").split("/")[-1]
    if not name or name in (".", "..") or ".." in name:
        return ""
    return name


def _referenced_media(db) -> set[str]:
    """Every local media filename still pointed at by a row.

    Avatar files are referenced by targets.avatar_url, profile_checks.pic_url,
    profile-change detections (media_url / old_text / new_text) and legacy
    media_items.local_path rows. Post/reel/story covers no longer exist.
    """
    from ..models import Detection, MediaItem, ProfileCheck, Target

    names: set[str] = set()

    def _add(value) -> None:
        v = str(value or "")
        # A remote URL that merely ends in .jpg is not a local file — but a
        # local reference is either '/media/<name>' or the bare '<name>'.
        if "/media/" not in v and "/" in v:
            return
        n = _file_name(v)
        if n and n.lower().endswith((".webp", ".jpg", ".jpeg", ".png")):
            names.add(n)

    for col in (MediaItem.local_path, MediaItem.image_url, Detection.media_url,
                Detection.old_text, Detection.new_text,
                Target.avatar_url, ProfileCheck.pic_url):
        try:
            for (value,) in db.query(col).all():
                _add(value)
        except Exception:
            continue
    return names


async def _rescue_remote_thumbnails(db, request, limit: int = 4) -> None:
    """Disabled: Activity is link-only, so no post/reel/story cover is stored.

    Kept as a no-op for older call sites and to make the policy explicit. Only
    profile avatars are downloaded, by ``_store_avatar``.
    """
    return


def _delete_pruned_files(names, db) -> None:
    """Delete the files of covers that were just pruned, then sweep leftovers.

    Called AFTER the commit on purpose: only once the rows are really gone may
    a file go, so a rollback can never leave a row pointing at a missing file.
    """
    try:
        from .media_store import MEDIA_DIR, sweep_orphans
    except Exception:
        return
    try:
        keep = _referenced_media(db)
    except Exception:
        keep = set()
    for n in set(names or []):
        if n in keep:
            continue
        try:
            (MEDIA_DIR / n).unlink()
        except OSError:
            pass
    # Slow housekeeping: old avatar files whose photo changed, and anything the
    # earlier row-only pruning left on disk. Throttled inside the store.
    try:
        sweep_orphans(keep)
    except Exception:
        pass


def _prune_storage(db, target, keep_media: int = 3) -> list[str]:
    """Keep the tables lean: only the newest N posts/reels per target, and
    only the CURRENT following list.

    Older snapshots were already compared in an earlier cycle and, whenever
    something actually changed, recorded as a Detection — so the raw rows are
    dead weight. The baseline for the next diff lives on the target itself
    (last_post_code / last_post_at / anchor_trail) and in the CURRENT
    FollowingLink rows, so nothing needed for detection is thrown away.

    Returns the cover filenames that lost their row, for the caller to delete
    from disk once the transaction has committed.
    """
    from ..models import FollowingLink, MediaItem

    dropped: list[str] = []
    try:
        media = (
            db.query(MediaItem)
            .filter(MediaItem.target_id == target.id,
                    MediaItem.kind.in_(("post", "reel")))
            .all()
        )
        if len(media) > keep_media:
            media.sort(key=lambda r: (r.taken_at or 0, r.id or 0), reverse=True)
            for row in media[keep_media:]:
                name = _file_name(row.local_path)
                if name:
                    dropped.append(name)
                db.delete(row)
    except Exception:
        pass

    try:
        # Old list out, latest list in: the unfollow events are already
        # stored as Detections, so the stale rows can go for good.
        for row in db.query(FollowingLink).filter_by(
                target_id=target.id, removed=True).all():
            db.delete(row)
    except Exception:
        pass

    return dropped


def _baseline_acceptable(fetched_len: int, expected: int) -> bool:
    """Store when the fetch is close enough to the account's real count.

    95% is the bar, first list or refresh: Instagram caps big lists anyway (2012
    on the profile, ~1973 visible), so demanding 98% meant a capped list was
    rejected forever. A shortfall of at most 2 covers the small profiles where
    Instagram hides one dead entry. Anything shorter is a scroll that stopped
    early — store nothing, allege nothing, retry next cycle.

    A capped list never removes a stored name: callers suppress removals when
    the fetch is shorter than the count, because a name nobody can see has not
    left. What is missing is always written on the target in plain words.
    """
    if expected <= 0:
        return fetched_len > 0
    if fetched_len >= expected - 2:
        return True
    return fetched_len * 100 >= expected * 95


def _count_move_detail(
    prev: int,
    new: int,
    saved: int | None = None,
    fetched: int | None = None,
    expected: int = 0,
) -> str | None:
    """Plain words when a following COUNT moved, else None.

    A count can move while the name list yields nothing new: Instagram hides a
    tail of big lists (2014 on the profile, 1973 visible), so "Followed X"
    would be a lie. "The count moved" is still a fact the admin wants to see,
    and this says exactly what the list side gave — stored, scrolled short, or
    not visible at all. When the caller cannot know about the list yet (the API
    path fetches later), it says nothing rather than guessing.
    """
    if prev < 0 or new < 0 or prev == new:
        return None
    note = ""
    if saved is not None:
        if saved < new:
            note = f" · {new - saved} names not exposed by Instagram"
    elif fetched is not None:
        if fetched > 0:
            pct = f" ({fetched * 100 // expected}%)" if expected else ""
            note = f" · list scrolled to {fetched}/{expected or '?'}{pct}, not stored"
        else:
            note = " · no following list visible this cycle"
    return f"Following count {prev} → {new} ({new - prev:+d}){note}"


def backoff_active(monitor_name: str) -> bool:
    return _backoff_until.get(monitor_name, 0.0) > time.time()


def backoff_seconds_left(monitor_name: str) -> int:
    """How long this session stays parked after a rate-limit, in seconds."""
    return max(0, int(_backoff_until.get(monitor_name, 0.0) - time.time()))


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
        from .human import pause as _hpause

        await _hpause("probe-load", 3.0, 6.0)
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


def _fallback_note(username: str, why: str) -> None:
    """Record why a page scrape produced nothing. Never silent — a swallowed
    reason is indistinguishable from "Instagram gave nothing"."""
    try:
        import time as _t

        with open("/tmp/fb_err.log", "a") as fh:
            fh.write(f"\n=== {username} :: {_t.strftime('%H:%M:%S')} :: {why}\n")
    except Exception:
        pass


def _dlg_pause(state: dict, lo: float = 4.0, hi: float = 9.0) -> float:
    """Random wait for the following-dialog flow (default 4-9s), never
    repeating the previous value — shared by the dialog opener and the
    scroll loop so the whole rhythm looks hand-driven."""
    import random as _rand

    v = round(_rand.uniform(lo, hi), 2)
    if abs(v - state.get("last", 0.0)) < 1.0:
        v = round(min(hi, v + 1.3), 2)
    state["last"] = v
    return v


async def _move_cursor(page, moves: int = 2) -> None:
    """Real mouse drift inside the viewport: never the same spot twice, with
    random pauses and the occasional small wheel nudge (which scrolls the
    dialog itself when the cursor happens to sit over it)."""
    import random as _rand

    try:
        vp = page.viewport_size or {"width": 1280, "height": 800}
        w, h = float(vp["width"]), float(vp["height"])
        last = None
        for _ in range(max(1, moves)):
            x = w * _rand.uniform(0.12, 0.88)
            y = h * _rand.uniform(0.12, 0.85)
            if last is not None and abs(x - last[0]) < 60 and abs(y - last[1]) < 60:
                x = w * _rand.uniform(0.12, 0.88)
                y = h * _rand.uniform(0.12, 0.85)
            last = (x, y)
            await page.mouse.move(x, y, steps=_rand.randint(4, 16))
            await asyncio.sleep(_rand.uniform(0.25, 1.1))
            if _rand.random() < 0.45:
                await page.mouse.wheel(0, _rand.randint(-160, 240))
                await asyncio.sleep(_rand.uniform(0.2, 0.7))
    except Exception:
        pass


async def _dialog_cursor(page, moves: int = 3) -> None:
    """Cursor drift over the OPEN following dialog, like someone reading the
    rows: a random spot inside the modal each time, a short glide, and the
    odd real wheel nudge (which is what makes Instagram fetch the next batch).
    Never the same point twice."""
    import random as _rand

    try:
        box = await page.evaluate("""() => {
            const d = document.querySelector('div[role="dialog"]');
            if (!d) return null;
            const r = d.getBoundingClientRect();
            if (!r || r.width < 80 || r.height < 80) return null;
            return {x: r.left, y: r.top, w: r.width, h: r.height};
        }""")
        if not box:
            await _move_cursor(page, moves)
            return
        bx, by = float(box["x"]), float(box["y"])
        bw, bh = float(box["w"]), float(box["h"])
        last = None
        for _ in range(max(1, moves)):
            x = bx + bw * _rand.uniform(0.18, 0.82)
            y = by + bh * _rand.uniform(0.22, 0.78)
            if last is not None and abs(x - last[0]) < 40 and abs(y - last[1]) < 40:
                x = bx + bw * _rand.uniform(0.18, 0.82)
                y = by + bh * _rand.uniform(0.22, 0.78)
            last = (x, y)
            await page.mouse.move(x, y, steps=_rand.randint(5, 18))
            await asyncio.sleep(_rand.uniform(0.45, 1.6))
            if _rand.random() < 0.55:
                await page.mouse.wheel(0, _rand.randint(90, 420))
                await asyncio.sleep(_rand.uniform(0.5, 1.7))
    except Exception:
        pass


_FOLLOW_URL_HINTS = ("graphql", "friendships", "following")
_FOLLOW_URL_IGNORE = (
    "chaining", "discover", "suggested", "reels", "timeline", "clips",
    "notifications", "direct_v2", "explore", "comments", "likes",
    # Followers are NOT following: never let a followers payload (REST
    # `/friendships/<pk>/followers/` or a GraphQL edge_followed_by) leak
    # into the following list.
    "/followers", "edge_followed_by",
)
_FOLLOW_HANDLE_RE = re.compile(r"^[a-z0-9._]{1,30}$")


class _FollowCapture:
    """Harvest the following list from the page's OWN JSON responses.

    Instagram renders the dialog from a JSON body: GraphQL
    `edge_follow.edges[].node`, the newer
    `xdt_api__v1__friendships__following__connection.users`, or the REST
    `friendships/<pk>/following/` payload. All of them are JSON, so the
    dialog's own request is the source of truth — we never call the API
    ourselves (that is what gets 429'd).

    A request event raises `inflight`; the scroll loop watches it and stops
    scrolling the instant a page is on the wire. Every response is parsed in
    the background and merged by pk (rename-safe) plus username.
    """

    MAX_NAMES = 12000

    def __init__(self) -> None:
        self.by_pk: dict[str, str] = {}
        self.pics: dict[str, str] = {}
        self.names: set[str] = set()
        self.pages = 0
        self.has_next: bool | None = None  # None = no list payload seen yet
        self.end_signal = False
        # A single "no more pages" is not proof: Instagram sends stray
        # one-item REST bodies mid-pagination that claim has_more=false while
        # the dialog's GraphQL paging is still open (diamond.dealer stopped at
        # 1368/2006 this way). Two independent "no"s are required.
        self.end_hits = 0
        # Profile's own following count, when known: a single "no more" is
        # trustworthy once we already hold ~all of it.
        self.expected = 0
        self.inflight = 0
        self.requests = 0
        self.arrivals = 0
        self.last_arrival = 0.0
        self.last_request_at = 0.0
        self.last_reason = ""
        self.label = ""
        self.last_cursor: tuple[float, float] | None = None
        self._tasks: set[asyncio.Task] = set()
        self._closed = False

    # -- wiring -----------------------------------------------------------
    def attach(self, page) -> None:
        page.on("request", self._on_request)
        page.on("response", self._on_response)

    def close(self) -> None:
        self._closed = True
        for t in list(self._tasks):
            try:
                t.cancel()
            except Exception:
                pass
        self._tasks.clear()

    def _on_request(self, req) -> None:
        try:
            u = (req.url or "").lower()
            if not any(h in u for h in _FOLLOW_URL_HINTS):
                return
            if any(h in u for h in _FOLLOW_URL_IGNORE):
                return
            self.requests += 1
            self.inflight += 1
            self.last_request_at = time.monotonic()
        except Exception:
            pass

    def _on_response(self, resp) -> None:
        try:
            u = (resp.url or "").lower()
            if self._closed or not any(h in u for h in _FOLLOW_URL_HINTS):
                return
            if any(h in u for h in _FOLLOW_URL_IGNORE):
                if self.inflight > 0:
                    self.inflight -= 1
                return
            task = asyncio.create_task(self._consume(resp, u))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        except Exception:
            pass

    # -- parsing ----------------------------------------------------------
    @staticmethod
    def _handle_ok(uname: str) -> bool:
        if not uname or not _FOLLOW_HANDLE_RE.match(uname):
            return False
        if uname.strip(".") != uname:
            return False
        return True

    async def _consume(self, resp, url: str) -> None:
        try:
            try:
                txt = await asyncio.wait_for(resp.text(), timeout=15)
            except Exception:
                txt = ""
            if txt:
                markers = ("edge_follow", "following__connection", "next_max_id")
                if any(m in txt for m in markers):
                    try:
                        data = json.loads(txt)
                    except Exception:
                        data = None
                    if data is not None:
                        before = len(self.names)
                        has_next = self._extract(data)
                        added = len(self.names) - before
                        if added or has_next is not None:
                            self.pages += 1
                            self.arrivals += 1
                            self.last_arrival = time.monotonic()
                            self._note_next(has_next, added)
                            self._log(
                                f"page {self.pages} · +{added} · total {len(self.names)}"
                                + (f" · has_next={has_next}" if has_next is not None else "")
                                + (f" · end={self.end_hits}" if has_next is False else "")
                            )
                        else:
                            self.last_reason = "json without follow nodes"
                elif "users" in txt and (
                    "friendships" in url or "following" in url
                ):
                    # Old REST payload. Same fields, same handling.
                    try:
                        data = json.loads(txt)
                    except Exception:
                        data = None
                    if isinstance(data, dict) and isinstance(data.get("users"), list):
                        before = len(self.names)
                        has_next = self._extract(data, root_follow=True)
                        added = len(self.names) - before
                        if added or has_next is not None:
                            self.pages += 1
                            self.arrivals += 1
                            self.last_arrival = time.monotonic()
                            size = len(data.get("users") or [])
                            self._note_next(has_next, added, rest=True, size=size)
                            self._log(
                                f"page {self.pages} (rest) · +{added} · total {len(self.names)}"
                                + (f" · users={size}" if size else "")
                                + (f" · has_next={has_next}" if has_next is not None else "")
                                + (f" · end={self.end_hits}" if has_next is False else "")
                            )
        except Exception as exc:
            self.last_reason = f"{type(exc).__name__}: {exc}"
        finally:
            if self.inflight > 0:
                self.inflight -= 1

    def _note_next(
        self,
        has_next: bool | None,
        added: int,
        rest: bool = False,
        size: int = 0,
    ) -> None:
        """Record Instagram's "has more pages?" flag without believing one
        lone "no".

        Real end: the dialog's own pager keeps returning has_next=false.
        Fake end: a stray 1-user REST body (or a throttled retry) claims
        has_more=false while GraphQL paging is still live. Only a second,
        independent "no" closes the list; anything that says "yes" resets the
        confirmation, so a resumed list keeps going.
        """
        if has_next is None:
            return
        if has_next:
            self.has_next = True
            self.end_hits = 0
            self.end_signal = False   # list resumed: a past "no" is void
            return
        self.has_next = False
        # Already holding (almost) the whole list: this "no" is the real tail,
        # no need to make an account sit through extra retries. Checked first
        # so a genuine 98% tail is still accepted in one beat.
        if self.expected and len(self.names) >= self.expected * 0.95:
            self.end_hits += 1
            self.end_signal = True
            self._log(
                f"end accepted at {len(self.names)}/{self.expected} · "
                f"{'rest' if rest else 'json'} · +{added}"
            )
            return
        if rest and size < 10 and added <= 1:
            # Cannot be the dialog's real tail while the count says thousands
            # remain; treat it as noise instead of the end of the world.
            self.last_reason = f"ignored stray REST end ({size} users)"
            self._log(f"ignored stray REST end · users={size} · +{added}")
            return
        self.end_hits += 1
        self._log(
            f"end claim {self.end_hits} · {'rest' if rest else 'json'} · +{added}"
            + (f" · users={size}" if size else "")
        )
        if self.end_hits >= 2:
            self.end_signal = True

    def _extract(self, data, root_follow: bool = False) -> bool | None:
        """Walk a JSON body, keep only nodes inside the follow edges."""
        has_next: bool | None = None

        def add(u) -> None:
            if not isinstance(u, dict):
                return
            uname = str(u.get("username") or "").strip().lower()
            if not self._handle_ok(uname):
                return
            if len(self.names) >= self.MAX_NAMES:
                return
            pk = str(u.get("pk") or u.get("id") or "").strip()
            if not pk.isdigit():
                pk = uname
            if pk not in self.by_pk:
                self.by_pk[pk] = uname
            self.names.add(uname)
            pic = str(u.get("profile_pic_url") or "")
            if pic:
                self.pics.setdefault(uname, pic[:1000])

        def walk(o, infollow: bool) -> None:
            nonlocal has_next
            if isinstance(o, dict):
                for k, v in o.items():
                    kl = str(k)
                    if kl in (
                        "edge_follow",
                        "xdt_api__v1__friendships__following__connection",
                    ):
                        walk(v, True)
                        continue
                    if infollow:
                        if kl == "users" and isinstance(v, list):
                            for u in v:
                                add(u)
                        elif kl == "edges" and isinstance(v, list):
                            for e in v:
                                if isinstance(e, dict) and isinstance(e.get("node"), dict):
                                    add(e["node"])
                        elif kl == "page_info" and isinstance(v, dict):
                            if "has_next_page" in v:
                                has_next = bool(v.get("has_next_page"))
                        elif kl == "next_max_id":
                            has_next = bool(v)
                        elif kl == "has_more":
                            has_next = bool(v)
                    if isinstance(v, (dict, list)):
                        walk(v, infollow)
            elif isinstance(o, list):
                for v in o:
                    walk(v, infollow)

        # REST payload: {"users": [...], "next_max_id": "12", "has_more": true}
        # sits at the root, with no edge_follow wrapper.
        if (
            isinstance(data, dict)
            and isinstance(data.get("users"), list)
            and ("next_max_id" in data or "has_more" in data or "page_size" in data)
        ):
            root_follow = True
        walk(data, bool(root_follow))
        return has_next

    async def harvest_embedded(self, page) -> int:
        """Some builds put the first page in the page's JSON, not a response."""
        try:
            blobs = await asyncio.wait_for(page.evaluate("""() => {
                const out = [];
                for (const s of Array.from(document.querySelectorAll('script[type="application/json"]'))) {
                    const t = s.textContent || '';
                    if (t.length > 200 && (t.includes('edge_follow') || t.includes('next_max_id') || t.includes('following__connection'))) {
                        out.push(t);
                    }
                }
                return out.slice(0, 4);
            }"""), timeout=20)
        except Exception:
            return 0
        before = len(self.names)
        for t in blobs or []:
            try:
                _before = len(self.names)
                has_next = self._extract(json.loads(t))
                self._note_next(has_next, len(self.names) - _before)
            except Exception:
                continue
        added = len(self.names) - before
        if added:
            self._log(f"embedded json · +{added} · total {len(self.names)}")
        return added

    def reset_if_stale(self, age: float = 60.0) -> None:
        """A request whose response never matched (redirect, abort) must not
        pin `inflight` forever and make every burst look busy."""
        if self.inflight > 0 and self.last_request_at:
            if time.monotonic() - self.last_request_at > age:
                self.inflight = 0

    async def settle(self, timeout: float = 20.0, since: float = 0.0) -> bool:
        """Wait until every list request on the wire has landed."""
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            self.reset_if_stale()
            if self.inflight <= 0 and self.last_arrival > since:
                return True
            await asyncio.sleep(0.2)
        return False

    def _log(self, msg: str) -> None:
        try:
            with open("/tmp/follow_pages.log", "a", encoding="utf-8") as fh:
                fh.write(f"{datetime.now():%H:%M:%S} {self.label} {msg}\n")
        except Exception:
            pass


_DLG_BOX_JS = """() => {
                    const d = document.querySelector('div[role="dialog"]');
                    if (!d) return null;
                    const r = d.getBoundingClientRect();
                    if (!r || r.width < 80 || r.height < 80) return null;
                    let sc = null;
                    for (const el of Array.from(d.querySelectorAll('*'))) {
                        const s = window.getComputedStyle(el);
                        if ((s.overflowY === 'auto' || s.overflowY === 'scroll')
                            && el.scrollHeight > el.clientHeight + 20) { sc = el; break; }
                    }
                    if (!sc) {
                        for (const el of Array.from(d.querySelectorAll('*'))) {
                            if (el.scrollHeight > el.clientHeight + 40 && el.clientHeight > 100) { sc = el; break; }
                        }
                    }
                    const sr = sc ? sc.getBoundingClientRect() : r;
                    const top = sc ? sc.scrollTop : 0;
                    const sh = sc ? sc.scrollHeight : 0;
                    const ch = sc ? sc.clientHeight : 0;
                    return {
                        x: r.left, y: r.top, w: r.width, h: r.height,
                        sx: sr.left, sy: sr.top, sw: sr.width, sh: sr.height,
                        top: top, height: sh, client: ch,
                        at_bottom: sc ? (top >= sh - ch - 40) : true
                    };
                }"""


_DLG_DOM_JS = """() => {
                    const d = document.querySelector('div[role="dialog"]');
                    if (!d) return {ok: false, names: []};
                    const suggested = Array.from(d.querySelectorAll('*')).find(el => {
                        const t = (el.innerText || '').trim();
                        return t === 'Suggested for you' || t === 'Suggestions for you' || t === 'Suggested';
                    });
                    const names = [];
                    for (const a of Array.from(d.querySelectorAll('a'))) {
                        const href = a.href || '';
                        if (!href.startsWith('https://www.instagram.com/')) continue;
                        if (suggested && (suggested.compareDocumentPosition(a) & Node.DOCUMENT_POSITION_FOLLOWING)) continue;
                        const u = href.replace('https://www.instagram.com/', '').split(/[/?#]/)[0].trim().toLowerCase();
                        if (!u || u.includes('direct') || u.includes('explore')) continue;
                        names.push(u);
                    }
                    return {ok: true, names: names};
                }"""


async def _dlg_box(page) -> dict | None:
    try:
        box = await asyncio.wait_for(page.evaluate(_DLG_BOX_JS), timeout=20)
        return box if isinstance(box, dict) else None
    except Exception:
        return None


async def _dlg_loader(page) -> bool:
    try:
        probe = await asyncio.wait_for(page.evaluate(_DLG_LOADING_JS), timeout=20)
        return bool(isinstance(probe, dict) and probe.get("loading"))
    except Exception:
        return False


async def _dlg_wait_loader(page, max_s: float = 30.0) -> bool:
    t0 = time.monotonic()
    while time.monotonic() - t0 < max_s:
        if not await _dlg_loader(page):
            return True
        await asyncio.sleep(0.4 + random.random() * 0.5)
    return False


async def _dlg_dom_names(page) -> set[str]:
    try:
        got = await asyncio.wait_for(page.evaluate(_DLG_DOM_JS), timeout=20)
    except Exception:
        return set()
    if not isinstance(got, dict):
        return set()
    return {str(x).strip().lower() for x in (got.get("names") or []) if x}


async def _open_follow_dialog(page, pause_state: dict) -> bool:
    """Click the profile's "following" link until the dialog is really up.

    Kept separate from the harvest loop so a dialog that closes itself mid
    scroll (Instagram does this on very long sessions) can be reopened and
    resumed — a closed panel must never be read as "no more names".
    """
    for _try in range(3):
        try:
            clicked = bool(await page.evaluate("""() => {
                const top = (a) => {
                    const r = a.getBoundingClientRect();
                    return r.top >= 0 && r.top < 460 && r.width > 0;
                };
                let f = Array.from(document.querySelectorAll('header a[href*="/following"]')).find(top);
                if (!f) {
                    f = Array.from(document.querySelectorAll('header a, header button, main a[href*="/following"]'))
                        .find(a => (a.innerText || '').toLowerCase().includes('following') && top(a));
                }
                if (f) { f.click(); return true; }
                return false;
            }"""))
        except Exception:
            clicked = False
        if clicked:
            await _move_cursor(page, 2)
            try:
                await page.wait_for_selector('div[role="dialog"]', timeout=12000)
                return True
            except Exception:
                pass
        if _try < 2:
            await asyncio.sleep(_dlg_pause(pause_state, 2.0, 5.0))
    return False


async def _dlg_burst(page, cap: _FollowCapture) -> bool:
    """One hand-driven scroll burst. Returns True when a page is on the wire.

    Cursor lands on a random spot inside the list and stays still for a
    random 3-12s, then the wheel creeps in small random nudges. The moment a
    request fires (or Instagram's spinner appears) the burst ends — the
    response is the data, the scroll was only the trigger.
    """
    cap.reset_if_stale()
    box = await _dlg_box(page)
    if not box:
        return False
    if await _dlg_loader(page):
        await _dlg_wait_loader(page, 30.0)
        await asyncio.sleep(0.7 + random.random() * 1.2)
    # Random point inside the list viewport (never the header buttons) and
    # never the same spot as last time: every burst lands somewhere new.
    x = y = 0.0
    for _ in range(8):
        x = float(box["sx"]) + float(box["sw"]) * random.uniform(0.24, 0.76)
        y = float(box["sy"]) + float(box["sh"]) * random.uniform(0.26, 0.74)
        last = cap.last_cursor
        if last is None or abs(x - last[0]) > 55 or abs(y - last[1]) > 45:
            break
    cap.last_cursor = (x, y)
    if cap.inflight > 0:
        return True
    try:
        await page.mouse.move(x, y, steps=random.randint(5, 16))
    except Exception:
        pass
    # Admin's rule: 1-3s hold at the new spot, a fresh random time every time.
    await asyncio.sleep(random.uniform(1.0, 3.0))
    if cap.inflight > 0:
        return True
    # 1) Real wheel nudges: the human part.
    for _ in range(random.randint(2, 4)):
        if cap.inflight > 0:
            return True
        try:
            await page.mouse.wheel(0, random.randint(140, 460))
        except Exception:
            pass
        await asyncio.sleep(random.uniform(0.7, 1.8))
        if await _dlg_loader(page):
            await _dlg_wait_loader(page, 8.0)
        if cap.inflight > 0:
            return True
    # 2) The actual trigger: Instagram only asks for the next page on a real
    #    scroll event. When the list is already pinned at the bottom the wheel
    #    moves nothing and fires nothing — so step back a little, then come
    #    down again, always dispatching the scroll event the dialog listens
    #    for. This is what makes every burst fetch, not every other one.
    try:
        await page.evaluate("""(back) => {
            const d = document.querySelector('div[role="dialog"]');
            if (!d) return;
            let sc = null;
            for (const el of Array.from(d.querySelectorAll('*'))) {
                const s = window.getComputedStyle(el);
                if ((s.overflowY === 'auto' || s.overflowY === 'scroll')
                    && el.scrollHeight > el.clientHeight + 20) { sc = el; break; }
            }
            if (!sc) return;
            try { sc.style.scrollBehavior = 'auto'; } catch (e) {}
            const bottom = sc.scrollHeight - sc.clientHeight;
            sc.scrollTop = Math.max(0, Math.min(sc.scrollTop, bottom) - back);
            sc.dispatchEvent(new Event('scroll', { bubbles: true }));
        }""", random.randint(140, 320))
        await asyncio.sleep(random.uniform(0.5, 1.2))
        await page.evaluate("""() => {
            const d = document.querySelector('div[role="dialog"]');
            if (!d) return;
            let sc = null;
            for (const el of Array.from(d.querySelectorAll('*'))) {
                const s = window.getComputedStyle(el);
                if ((s.overflowY === 'auto' || s.overflowY === 'scroll')
                    && el.scrollHeight > el.clientHeight + 20) { sc = el; break; }
            }
            if (!sc) return;
            try { sc.style.scrollBehavior = 'auto'; } catch (e) {}
            sc.scrollTop = sc.scrollHeight;
            sc.dispatchEvent(new Event('scroll', { bubbles: true }));
            setTimeout(() => {
                try { sc.dispatchEvent(new Event('scroll', { bubbles: true })); } catch (e) {}
            }, 140);
        }""")
    except Exception:
        pass
    # 3) Give Instagram a moment to put the request on the wire.
    for _ in range(8):
        await asyncio.sleep(0.4 + random.random() * 0.4)
        if cap.inflight > 0:
            return True
        if await _dlg_loader(page):
            await _dlg_wait_loader(page, 8.0)
            if cap.inflight > 0:
                return True
    return cap.inflight > 0


_DLG_SCROLL_JS = """async (args) => {
                    const {pauses, fracs, blocks, ups, off, rounds} = args;
                    const at = (arr, k) => arr[(off + k) % arr.length];
                    const dialog = document.querySelector('div[role="dialog"]');
                    if (!dialog) return {ok: false, seen: (window.__dlg && window.__dlg.seen) || []};
                    if (!window.__dlg) window.__dlg = {seen: []};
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
                    const have = new Set(window.__dlg.seen);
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
                                have.add(u);
                            }
                        }
                    };
                    collect();
                    // A hand never teleports the list: it creeps down over one
                    // to three seconds. Smooth stepping is also gentler on
                    // Instagram's lazy-loader, which is what actually fetches
                    // the names below the fold.
                    const smoothTo = (target, dur) => new Promise((res) => {
                        const start = scrollable.scrollTop;
                        const dist = target - start;
                        if (Math.abs(dist) < 2) {
                            try { scrollable.scrollTop = target; } catch (e) {}
                            return res();
                        }
                        const t0 = performance.now();
                        let done = false;
                        const finish = () => {
                            if (done) return;
                            done = true;
                            try { scrollable.scrollTop = target; } catch (e) {}
                            try { scrollable.dispatchEvent(new Event('scroll', { bubbles: true })); } catch (e) {}
                            res();
                        };
                        const step = () => {
                            if (done) return;
                            const p = Math.min(1, (performance.now() - t0) / dur);
                            const e = p < 0.5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2;
                            try { scrollable.scrollTop = start + dist * e; } catch (err) {}
                            try { scrollable.dispatchEvent(new Event('scroll', { bubbles: true })); } catch (err) {}
                            if (p < 1) {
                                try { requestAnimationFrame(step); } catch (err) { setTimeout(step, 60); }
                            } else {
                                finish();
                            }
                        };
                        // Watchdog: a throttled/background tab must never hang
                        // the whole chunk on an animation that cannot paint.
                        setTimeout(finish, dur + 700);
                        step();
                    });
                    const grow = [];
                    let nogrow = 0;
                    let spins = 0;
                    let stalled = false;
                    const sleepMs = (ms) => new Promise(r => setTimeout(r, ms));
                    // Instagram spins a loader at the bottom while the next
                    // batch is on the way. A person stops scrolling, waits for
                    // the loader to finish, and only then scrolls again.
                    const loading = () => {
                        try {
                            if (dialog.querySelector('[role="progressbar"]')) return true;
                            if (dialog.querySelector('svg[aria-label*="Loading" i]')) return true;
                            if (dialog.querySelector('[aria-label*="Loading" i]')) return true;
                            if (dialog.querySelector('[class*="spinner" i]')) return true;
                            // Instagram's little round spinner is an animated
                            // svg (animate / animateTransform) or an element
                            // with a CSS spin. Both mean "a batch is coming",
                            // so the list is loading, not finished.
                            for (const svg of Array.from(dialog.querySelectorAll('svg'))) {
                                try {
                                    if (svg.querySelector('animate, animateTransform')) return true;
                                    const an = window.getComputedStyle(svg).animationName || '';
                                    if (an && an !== 'none') return true;
                                } catch (e) {}
                            }
                            for (const el of Array.from(dialog.querySelectorAll('[role="img"], [class*="spinner" i]'))) {
                                try {
                                    const an = window.getComputedStyle(el).animationName || '';
                                    if (an && an !== 'none') return true;
                                } catch (e) {}
                            }
                            return false;
                        } catch (e) { return false; }
                    };
                    const waitLoaded = async (maxMs) => {
                        const t0 = performance.now();
                        while (performance.now() - t0 < maxMs) {
                            if (!loading()) return true;
                            await sleepMs(350 + Math.random() * 400);
                        }
                        return false;
                    };
                    for (let j = 0; j < rounds; j++) {
                        const frac = fracs[(off + j) % fracs.length] || 1;
                        const up = ups[(off + j) % ups.length];
                        const size0 = have.size;
                        // Loader up before we touch anything: let it finish.
                        const waitedStart = loading();
                        if (waitedStart) {
                            await waitLoaded(30000);
                            await sleepMs(700 + Math.random() * 1200);
                        }
                        const bottom = Math.max(0, scrollable.scrollHeight - scrollable.clientHeight);
                        const at_bottom = scrollable.scrollTop >= bottom - 40;
                        if (at_bottom) {
                            // Instagram only loads the next batch when the list
                            // actually reaches its bottom: pin it, slowly, then
                            // wait like someone waiting for more rows.
                            await smoothTo(scrollable.scrollHeight, 1200 + 1000 * frac);
                        } else if (up && j % 3 !== 0) {
                            // human re-read: a slow swipe back up
                            await smoothTo(Math.max(0, scrollable.scrollTop - 110 - 240 * frac), 800 + 900 * frac);
                        } else {
                            // advance a random share of the REMAINING distance,
                            // slowly, the way a real wheel would
                            const remaining = bottom - scrollable.scrollTop;
                            await smoothTo(
                                scrollable.scrollTop + remaining * (0.45 + 0.40 * frac),
                                1500 + 1700 * frac,
                            );
                        }
                        try {
                            scrollable.dispatchEvent(new Event('scroll', { bubbles: true }));
                        } catch (e) {}
                        const rows = dialog.querySelectorAll('a[href*="instagram.com/"]');
                        if (rows.length > 0) {
                            // Only reveal the last row when it is BELOW the
                            // viewport. scrollIntoView on a row that sits above
                            // the viewport yanks the list back to the top and
                            // the next batch never loads (that was a real
                            // stall), so this never scrolls backwards.
                            const last = rows[rows.length - 1];
                            try {
                                const lr = last.getBoundingClientRect();
                                const sr = scrollable.getBoundingClientRect();
                                if (lr.top > sr.bottom - 8) {
                                    last.scrollIntoView({ block: 'nearest' });
                                }
                            } catch (e) {}
                        }
                        await new Promise(r => setTimeout(r, (pauses[(off + j) % pauses.length] || 5) * 1000));
                        // A loader that appeared after the scroll also has to
                        // finish before the round can be judged.
                        const waitedEnd = loading();
                        if (waitedEnd) await waitLoaded(30000);
                        collect();
                        grow.push([Math.round(scrollable.scrollTop), scrollable.scrollHeight, have.size]);
                        // Instagram caps the visible list for some accounts:
                        // three quiet rounds mean we are done — stop waiting.
                        if (have.size > size0) {
                            nogrow = 0;
                        } else if ((waitedStart || waitedEnd) && spins < 6) {
                            // The round was spent waiting on its loader, so it
                            // is not evidence that the list has ended.
                            spins++;
                            nogrow = 0;
                        } else {
                            nogrow++;
                            if (nogrow >= 3) {
                                // The admin's rule: three quiet rounds are a
                                // retry, not a verdict. Before calling the list
                                // finished, sit at the bottom like a person and
                                // watch: if Instagram's loader is up, let it
                                // load; if names land, keep harvesting. Only
                                // "no loader AND no new names" ends it.
                                let grew = false;
                                let sawLoader = false;
                                const settleLong = performance.now() + 45000;
                                const settleShort = performance.now() + 9000;
                                while (performance.now() < (sawLoader ? settleLong : settleShort)) {
                                    const up = loading();
                                    if (up) {
                                        sawLoader = true;
                                        await waitLoaded(30000);
                                    }
                                    await sleepMs(700 + Math.random() * 900);
                                    collect();
                                    if (have.size > size0) { grew = true; break; }
                                }
                                if (grew) { nogrow = 0; continue; }
                                stalled = true;
                                break;
                            }
                        }
                    }
                    window.__dlg.seen = Array.from(have);
                    return {ok: true, seen: window.__dlg.seen, grow: grow, stalled: stalled};
                }"""


# One explicit look at the dialog between scroll chunks: is Instagram's
# loader on screen right now? Python asks this before it ever treats the list
# as finished, so a spinner is never mistaken for "end of list".
_DLG_LOADING_JS = """() => {
                    const dialog = document.querySelector('div[role="dialog"]');
                    if (!dialog) return {ok: false, loading: false, names: 0};
                    const loading = () => {
                        try {
                            if (dialog.querySelector('[role="progressbar"]')) return true;
                            if (dialog.querySelector('[aria-label*="Loading" i]')) return true;
                            if (dialog.querySelector('[class*="spinner" i]')) return true;
                            for (const svg of Array.from(dialog.querySelectorAll('svg'))) {
                                try {
                                    if (svg.querySelector('animate, animateTransform')) return true;
                                    const an = window.getComputedStyle(svg).animationName || '';
                                    if (an && an !== 'none') return true;
                                } catch (e) {}
                            }
                            return false;
                        } catch (e) { return false; }
                    };
                    const seen = (window.__dlg && window.__dlg.seen) || [];
                    return {ok: true, loading: loading(), names: seen.length,
                            seen: seen};
                }"""


_DLG_WAKE_JS = """async () => {
                    const dialog = document.querySelector('div[role="dialog"]');
                    if (!dialog) return {ok: false};
                    let sc = null;
                    for (const d of Array.from(dialog.querySelectorAll('*'))) {
                        const st = window.getComputedStyle(d);
                        if ((st.overflowY === 'auto' || st.overflowY === 'scroll')
                            && d.scrollHeight > d.clientHeight + 20) {
                            sc = d; break;
                        }
                    }
                    if (!sc) return {ok: false};
                    const sleep = (ms) => new Promise(r => setTimeout(r, ms));
                    const glide = (target, dur) => new Promise((res) => {
                        const start = sc.scrollTop;
                        const dist = target - start;
                        const t0 = performance.now();
                        let done = false;
                        const fin = () => {
                            if (done) return;
                            done = true;
                            try { sc.scrollTop = target; } catch (e) {}
                            try { sc.dispatchEvent(new Event('scroll', { bubbles: true })); } catch (e) {}
                            res();
                        };
                        setTimeout(fin, dur + 600);
                        const step = () => {
                            if (done) return;
                            const p = Math.min(1, (performance.now() - t0) / dur);
                            const e = p < 0.5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2;
                            try { sc.scrollTop = start + dist * e; } catch (err) {}
                            try { sc.dispatchEvent(new Event('scroll', { bubbles: true })); } catch (err) {}
                            if (p < 1) requestAnimationFrame(step); else fin();
                        };
                        step();
                    });
                    const vh = sc.clientHeight || 600;
                    // A person scrolls back up to re-read a name, sits there, then
                    // comes down again. That pause is what lets a throttled
                    // pagination send the next batch after going quiet.
                    await glide(Math.max(0, sc.scrollTop - vh * 2), 1200);
                    await sleep(3500 + Math.random() * 3500);
                    await glide(sc.scrollTop + vh * 3, 1800);
                    await sleep(6000 + Math.random() * 6000);
                    await glide(sc.scrollHeight, 2600);
                    await sleep(1500 + Math.random() * 2000);
                    return {ok: true, top: Math.round(sc.scrollTop),
                            height: Math.round(sc.scrollHeight)};
                }"""


async def _page_stories(page, username: str, beat=None) -> tuple[list[dict], bool]:
    """Active stories, read the way a person sees them.

    The JSON API is throttled, so the only signal is the page itself: a story
    ring around the profile photo means this account has a live story. We click
    the PHOTO (random point, random moment, cursor gliding in — never the same
    spot twice) and read Instagram's own viewer payload instead of swiping, so
    no frame is flipped through. Both the GraphQL/XHR response and the JSON
    blobs the shell embeds are parsed; a frame that was already stored can
    never fire twice (the caller keys on media_pk).

    Returns (frames sorted by time, ring_seen).
    """
    import json as _json

    out: dict[str, dict] = {}
    payloads: list = []

    def _grab(resp) -> None:
        u = (resp.url or "").lower()
        if "reels_media" in u or "graphql" in u or "story" in u:
            if len(payloads) < 16:
                payloads.append(resp)

    def _img_of(node: dict) -> str:
        try:
            cands = ((node.get("image_versions2") or {}).get("candidates") or [])
            if cands:
                best = max(cands, key=lambda c: int(c.get("width") or 0))
                u = str(best.get("url") or "")
                if u:
                    return u
        except Exception:
            pass
        for key in ("display_url", "image_url", "thumbnail_url", "thumbnail_src"):
            u = str(node.get(key) or "")
            if u.startswith("https://"):
                return u
        try:
            vv = node.get("video_versions") or []
            if vv:
                return str(vv[0].get("url") or "")
        except Exception:
            pass
        return ""

    def _walk(node, acc: list) -> None:
        if isinstance(node, dict):
            if "pk" in node and "taken_at" in node:
                acc.append(node)
            for v in node.values():
                _walk(v, acc)
        elif isinstance(node, list):
            for v in node:
                _walk(v, acc)

    def _absorb(data) -> None:
        acc: list = []
        _walk(data, acc)
        for it in acc:
            pk = str(it.get("pk") or it.get("id") or "").split("_")[0]
            if not pk.isdigit() or pk in out:
                continue
            ts = int(it.get("taken_at") or 0)
            if ts <= 0:
                continue
            img = _img_of(it)
            if not img and not it.get("story_media_has_audio") and not it.get("has_audio"):
                # no cover and no story marker at all: not a story frame
                if not (it.get("media_type") in (1, 2) or it.get("original_width")):
                    continue
            out[pk] = {"pk": pk, "taken_at": ts, "img": img, "video": bool(it.get("video_versions"))}

    try:
        page.on("response", _grab)
        box = await page.evaluate("""async () => {
            const root = document.querySelector('header') || document.body;
            const rect = (el) => {
                try {
                    const r = el.getBoundingClientRect();
                    return r && r.width > 0 ? r : null;
                } catch (e) { return null; }
            };
            const sized = (r) => r && r.width >= 36 && r.width <= 480
                && Math.abs(r.width - r.height) < 34;
            // the profile photo first: the ring is judged by how close it sits
            // to it, so a highlight circle elsewhere can never win
            let photo = null;
            for (const im of root.querySelectorAll('img')) {
                const alt = (im.alt || '').toLowerCase();
                const named = alt.includes('profile picture') || alt.includes('profile photo');
                const r = rect(im);
                if (!named && !(r && sized(r))) continue;
                if (!photo) photo = {el: im, r: r, alt: im.alt || ''};
            }
            // Bring the photo and its ring fully on screen first: a click at a
            // half-offscreen point misses and looks like a dead bot.
            if (photo && photo.el && photo.el.scrollIntoView) {
                try { photo.el.scrollIntoView({block: 'center', inline: 'center'}); } catch (e) {}
                await new Promise(r => setTimeout(r, 260));
                photo.r = rect(photo.el);
            }
            const rings = [];
            const push = (r, how, el) => {
                if (!sized(r)) return;
                const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
                let dist = 0;
                if (photo && photo.r) {
                    const px = photo.r.left + photo.r.width / 2;
                    const py = photo.r.top + photo.r.height / 2;
                    dist = Math.hypot(cx - px, cy - py);
                }
                rings.push({r: r, how: how, dist: dist, el: el});
            };
            for (const c of root.querySelectorAll('canvas')) push(rect(c), 'canvas', c);
            for (const e of root.querySelectorAll('div, span, a, button, svg')) {
                const r = rect(e);
                if (!sized(r)) continue;
                const cs = getComputedStyle(e);
                if (/gradient/i.test(cs.backgroundImage || '')) { push(r, 'gradient', e); continue; }
                if (e.tagName.toLowerCase() === 'svg'
                    && /gradient/i.test(cs.stroke || '')) push(r, 'svg', e);
            }
            for (const a of root.querySelectorAll('a[href*="/stories/"]')) push(rect(a), 'link', a);
            for (const e of root.querySelectorAll('[aria-label]')) {
                const lab = (e.getAttribute('aria-label') || '').toLowerCase();
                if (/story|stories/.test(lab)) push(rect(e), 'aria', e);
            }
            let best = null;
            for (const c of rings) {
                const near = photo && photo.r ? c.dist <= 150 : true;
                if (!near && photo) continue;
                if (!best || c.r.width > best.r.width) best = c;
            }
            if (!best) {
                for (const c of rings) if (!best || c.r.width > best.r.width) best = c;
            }
            let target = best ? best.r : null;
            let how = best ? best.how : 'none';
            if (!target && photo) {
                const wrap = photo.el.closest('button, a, [role="button"]')
                    || photo.el.parentElement || photo.el;
                const r = rect(wrap) || photo.r;
                if (r && r.width >= 36) { target = r; how = 'photo'; }
            }
            if (!target) {
                return {found: false, ring: !!best, ringHow: how, alt: photo ? photo.alt : ''};
            }
            // The ring is often drawn on a wrapper that is bigger than the
            // clickable link, so the click has to land in BOTH: intersect the
            // ring band with the clickable element that owns it.
            let wrapRect = null;
            if (best && best.el) {
                const w = best.el.closest('button, a, [role="button"]');
                if (w) wrapRect = rect(w);
            }
            if (!wrapRect && photo) {
                const w = photo.el.closest('button, a, [role="button"]') || photo.el.parentElement;
                if (w) wrapRect = rect(w);
            }
            const base = wrapRect || target;
            return {
                found: true,
                ring: !!best,
                ringHow: how,
                cx: base.left + base.width / 2,
                cy: base.top + base.height / 2,
                rr: target ? Math.min(target.width, target.height) / 2 : 0,
                wr: wrapRect ? Math.min(wrapRect.width, wrapRect.height) / 2 : 0,
                w: base.width,
                h: base.height,
                alt: photo ? photo.alt : '',
            };
        }""") or {}
        ring = bool(box.get("ring"))
        if not box.get("found") or float(box.get("w") or 0) < 36:
            _fallback_note(
                username,
                "stories: no profile photo or story ring in the header "
                f"(found={box.get('found')} ring={box.get('ring')} "
                f"how={box.get('ringHow')} w={box.get('w')} h={box.get('h')} "
                f"alt={box.get('alt')!r})",
            )
            return [], ring, {}
        if not ring:
            # No ring around the photo = nothing live to open. Same rule the
            # admin reads on screen, so nothing is clicked and nothing alleged.
            return [], False, {}
        # A dialog that was already on screen must never count as "the story
        # opened" — remember what the page looked like before the click.
        _pre_dialogs = 0
        _pre_path = ""
        try:
            _pre = await page.evaluate(
                """() => ({dialogs: document.querySelectorAll('div[role="dialog"]').length,
                          path: location.pathname})"""
            ) or {}
            _pre_dialogs = int(_pre.get("dialogs") or 0)
            _pre_path = str(_pre.get("path") or "")
        except Exception:
            pass
        # Click the RING itself, never the middle of the photo and never the
        # same spot twice: a random angle on the circle, a random radius inside
        # the band, a random beat and a cursor that glides there. Any point on
        # that ring opens the story, which is exactly how a person does it.
        import math as _math

        cx = float(box.get("cx") or 0.0)
        cy = float(box.get("cy") or 0.0)
        rr = float(box.get("rr") or 0.0)
        wr = float(box.get("wr") or 0.0)
        # The click must sit ON the ring, never outside it: the band is the
        # outermost sliver of the ring element (93-99% of its radius), capped
        # by the clickable avatar so it can never fall off the button.
        band = [v for v in (rr, wr) if v > 0]
        radius = min(band) if band else 0.0
        vp = page.viewport_size or {"width": 1280, "height": 800}
        vw, vh = float(vp["width"]), float(vp["height"])
        _last_ang: list[float] = []

        def _ring_point() -> tuple[float, float]:
            ang = random.uniform(0.0, 2.0 * _math.pi)
            if _last_ang:
                for _ in range(6):
                    diff = abs((ang - _last_ang[0] + _math.pi) % (2.0 * _math.pi) - _math.pi)
                    if diff > 0.6:
                        break
                    ang = random.uniform(0.0, 2.0 * _math.pi)
            _last_ang[:] = [ang]
            rad = radius * random.uniform(0.93, 0.99)
            px = cx + _math.cos(ang) * rad
            py = cy + _math.sin(ang) * rad
            px = min(max(px, 3.0), vw - 3.0)
            py = min(max(py, 3.0), vh - 3.0)
            return px, py

        opened = False
        for attempt in (1, 2):
            px, py = _ring_point()
            try:
                await page.mouse.move(
                    px + random.uniform(-90, 90), py + random.uniform(-90, 90),
                    steps=random.randint(6, 20),
                )
                await asyncio.sleep(random.uniform(0.5, 2.2))
                await page.mouse.move(px, py, steps=random.randint(4, 12))
                await asyncio.sleep(random.uniform(0.3, 1.3))
                await page.mouse.click(px, py, delay=random.randint(70, 190))
            except Exception as exc:
                _fallback_note(username, f"stories: ring click failed: {type(exc).__name__}: {exc}")
                return [], ring, {}
            # Did the story actually open? Different random point if not.
            for _ in range(10):
                if payloads:
                    break
                await asyncio.sleep(0.6)
            try:
                st = await page.evaluate(
                    """() => ({dialogs: document.querySelectorAll('div[role="dialog"]').length,
                              path: location.pathname})"""
                ) or {}
                path_now = str(st.get("path") or "")
                opened = bool(payloads) or int(st.get("dialogs") or 0) > _pre_dialogs \
                    or (path_now != _pre_path and path_now.startswith("/stories/"))
            except Exception:
                opened = bool(payloads)
            if opened:
                break
            if attempt == 1:
                await asyncio.sleep(random.uniform(1.5, 3.5))
        if not opened:
            _fallback_note(
                username,
                f"stories: ring={box.get('ringHow')} but two ring clicks opened nothing",
            )
            return [], ring, {}
        # Let the viewer's own request land, then watch it for a beat.
        for _ in range(12):
            if payloads:
                break
            await asyncio.sleep(0.7)
        await asyncio.sleep(2.0 + random.random() * 3.5)
        if beat is not None:
            try:
                beat()
            except Exception:
                pass

        _parsed: set[int] = set()

        async def _parse_all() -> None:
            """Absorb every response so far + the JSON blobs in the shell."""
            for _k, _resp in enumerate(payloads):
                if _k in _parsed:
                    continue
                _parsed.add(_k)
                try:
                    _txt = await _resp.text()
                except Exception:
                    continue
                if "taken_at" not in _txt:
                    continue
                try:
                    _absorb(_json.loads(_txt))
                except Exception:
                    continue
            try:
                _blobs = await page.evaluate("""() => Array.from(
                    document.querySelectorAll('script[type="application/json"]'))
                    .map(s => (s.textContent || '').slice(0, 400000))""")
            except Exception:
                _blobs = []
            for _txt in _blobs or []:
                if "taken_at" not in (_txt or ""):
                    continue
                try:
                    _absorb(_json.loads(_txt))
                except Exception:
                    continue

        _next_ang: list[float] = []

        async def _click_next() -> bool:
            """Step forward. The arrow is a small round button, so the click
            lands on a random spot inside that circle — never its centre and
            never the same spot twice."""
            try:
                _nb = await page.evaluate("""() => {
                    const b = document.querySelector(
                        'button[aria-label="Next"], button[aria-label="Next story"], '
                        + 'button[aria-label="Next Story"]');
                    if (!b) return null;
                    const r = b.getBoundingClientRect();
                    if (r.width < 4) return null;
                    return {x: r.left, y: r.top, w: r.width, h: r.height};
                }""")
            except Exception:
                _nb = None
            if not _nb:
                try:
                    await page.keyboard.press("ArrowRight")
                    return True
                except Exception:
                    return False
            _cx = float(_nb["x"]) + float(_nb["w"]) / 2.0
            _cy = float(_nb["y"]) + float(_nb["h"]) / 2.0
            _rad = min(float(_nb["w"]), float(_nb["h"])) / 2.0
            _a = random.uniform(0.0, 2.0 * _math.pi)
            if _next_ang:
                for _ in range(6):
                    if abs((_a - _next_ang[0] + _math.pi) % (2.0 * _math.pi) - _math.pi) > 0.6:
                        break
                    _a = random.uniform(0.0, 2.0 * _math.pi)
            _next_ang[:] = [_a]
            _d = _rad * random.uniform(0.45, 0.90)
            _px = _cx + _math.cos(_a) * _d
            _py = _cy + _math.sin(_a) * _d
            try:
                await page.mouse.move(
                    _px + random.uniform(-50, 50), _py + random.uniform(-50, 50),
                    steps=random.randint(4, 12),
                )
                await asyncio.sleep(random.uniform(0.25, 0.9))
                await page.mouse.move(_px, _py, steps=random.randint(3, 8))
                await asyncio.sleep(random.uniform(0.15, 0.6))
                await page.mouse.click(_px, _py, delay=random.randint(60, 160))
            except Exception:
                return False
            return True

        await _parse_all()
        # The dashes at the top say how many frames the reel has.
        segments = 0
        try:
            segments = int(await page.evaluate("""() => {
                const pb = document.querySelectorAll('[role="progressbar"]');
                if (pb.length) return pb.length;
                const bars = Array.from(document.querySelectorAll('div'))
                    .filter(d => {
                        const r = d.getBoundingClientRect();
                        return r.height > 0 && r.height <= 4 && r.width > 6 && r.width < 90;
                    });
                return bars.length >= 1 && bars.length <= 40 ? bars.length : 0;
            }""") or 0)
        except Exception:
            segments = 0
        # Watch a random while, step at a random moment: a person flips through
        # a few frames (2-9s each) instead of closing instantly.
        steps = 0
        if out and len(out) > 1 and random.random() < 0.75:
            steps = random.randint(1, min(3, len(out) - 1))
        for _k in range(steps):
            await asyncio.sleep(random.uniform(2.0, 9.0))
            await _click_next()
            if beat is not None:
                try:
                    beat()
                except Exception:
                    pass
        # Nothing may be missed: if the dashes promise more frames than the
        # payload handed over, keep stepping and re-reading until they match.
        _topup = 0
        while segments > len(out) and _topup < 3:
            _topup += 1
            await asyncio.sleep(random.uniform(1.5, 4.0))
            await _click_next()
            await asyncio.sleep(random.uniform(1.5, 3.5))
            await _parse_all()
        await _parse_all()
        if segments and segments > len(out):
            _fallback_note(
                username,
                f"stories: only {len(out)}/{segments} frames parsed after stepping",
            )
        steps += _topup
        if ring and not out:
            _fallback_note(
                username,
                f"stories: ring={box.get('ringHow') or 'yes'} but the viewer gave no frames "
                f"({len(payloads)} response(s), dashes {segments}, steps {steps})",
            )
        return sorted(out.values(), key=lambda s: s["taken_at"]), ring, {
            "segments": int(segments or len(out)),
            "steps": steps,
        }
    except Exception as exc:
        # Never silent: a dead viewer must not look like "no story today".
        _fallback_note(username, f"stories page failed: {type(exc).__name__}: {exc}")
        return [], False, {}
    finally:
        # Leave the story viewer the way a person would (no swiping, no likes).
        try:
            await page.keyboard.press("Escape")
            await asyncio.sleep(random.uniform(0.6, 1.8))
        except Exception:
            pass


async def _store_story_frames(db, target, username: str, frames: list[dict],
                              request, watch_ts: int) -> int:
    """Store the page's story frames and return how many are NEW to the user.

    People post stories in gaps of minutes or hours, so a check almost always
    walks a reel that still holds frames seen minutes ago. A frame that is
    already in the DB never re-fires (strict media_pk dedupe) — the second
    look only reports what was not there before.

    Frames older than the watch start were never "new" to this user: they are
    stored silently, like the grid rule. Frames past the 26h window are not
    reported as live at all, and expired rows are pruned so a reused pk can
    never collide with a dead one.
    """
    import time as _t

    from ..models import Detection, MediaItem

    now_ts = int(_t.time())
    live_cut = now_ts - 26 * 3600
    known = {
        m.media_pk
        for m in db.query(MediaItem).filter_by(target_id=target.id, kind="story").all()
    }
    story_link = f"{BASE}/stories/{username.lower()}/"
    added = 0
    for frame in frames:
        pk = str(frame.get("pk") or "")
        ts = int(frame.get("taken_at") or 0)
        img = str(frame.get("img") or "")
        if not pk.isdigit() or pk in known:
            continue
        if ts < live_cut:
            continue  # expired frame: not a live story
        known.add(pk)
        db.add(MediaItem(
            target_id=target.id, media_pk=pk, kind="story",
            shortcode="", permalink=story_link,
            caption="", image_url="", taken_at=ts,
        ))
        if ts < watch_ts:
            continue
        db.add(Detection(
            account=username,
            type="New story",
            detail="New story frame · expires in ~24 h",
            caption="Story frame, expiring soon.",
            link=story_link,
            media_url="",
            taken_at=ts,
        ))
        added += 1
    # Stories die after ~24h: keep only the live window.
    db.query(MediaItem).filter(
        MediaItem.target_id == target.id,
        MediaItem.kind == "story",
        MediaItem.taken_at < live_cut,
    ).delete(synchronize_session=False)
    return added


async def _page_fallback(ctx, username: str, stored_following: int = 0,
                     has_baseline: bool = False, stored_posts: int = 0,
                     anchor_codes: list | None = None, beat=None,
                     monitor_name: str = "") -> dict | None:
    """Light page scrape when the JSON API is 429-throttled.

    Following-list protocol (strict): private accounts are never touched.
    Otherwise the count comes first — if it matches the stored count AND a
    baseline exists, the list dialog is not even opened. On change (or no
    baseline) the dialog scrolls slow and human: random 3-8s pauses, never
    the same pause twice in a row, all the way to the end.

    Returns dict(posts, followers, following, bio, is_private) or None. Page loads
    are cheaper than API bursts and still prove the session is alive.
    is_private is True when the page shows the "This profile is private"
    banner (same signal the user sees on instagram.com/<handle>/).
    """
    import re as _re

    async def _slow_pause(state: dict) -> None:
        # Following-dialog scrolling rhythm: 6-10s random, never the same
        # value twice in a row (the dialog is the slow, human-looking part).
        await asyncio.sleep(_dlg_pause(state, 6.0, 10.0))

    page = await ctx.new_page()
    gql_seen: list = []
    # Following-list JSON: attached before the profile even loads, so the
    # dialog's first page (fetched on open, before any scroll) is captured.
    follow_cap = _FollowCapture()
    follow_cap.label = username
    follow_cap.attach(page)
    try:
        page.on("response", lambda r: gql_seen.append(r) if "graphql" in (r.url or "") else None)
        page.set_default_timeout(30000)
        # Hard deadline: a wedged browser must never eat the whole cycle.
        await asyncio.wait_for(
            page.goto(f"{BASE}/{username}/", wait_until="domcontentloaded", timeout=30000),
            timeout=45,
        )
        from .human import pause as _hpause3

        await _hpause3("page-load", 4.0, 7.0)
        # The counts line paints a moment after DOMContentLoaded on big
        # profiles. Reading ONCE and bailing looked exactly like "Instagram
        # gave nothing" and silently dropped the whole check (that is what
        # happened to diamond.dealer) — so try a few times, and always say
        # WHY we gave up.
        body = ""
        for _try in range(3):
            body = await page.evaluate("() => (document.body.innerText || '').slice(0, 4000)")
            body = " ".join((body or "").split())
            if body and (_re.search(r"([\d,]+)\s+posts", body)
                         or _re.search(r"([\d,.KMB]+)\s+followers", body)):
                break
            await asyncio.sleep(_dlg_pause({"last": 0.0}, 3.0, 6.0))
        if not body:
            _fallback_note(username, "empty page body")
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
            _fallback_note(username, f"no counts in body: {body[:300]}")
            return None
        try:
            posts = int((m_posts.group(1) if m_posts else "0").replace(",", ""))
        except Exception:
            posts = 0
        expected_following = 0
        async def _scan_gql() -> dict:
            found = {"followers": 0, "following": 0, "posts": 0}
            try:
                for resp in gql_seen:
                    try:
                        txt = await resp.text()
                    except Exception:
                        continue
                    if "follower_count" not in txt and "following_count" not in txt:
                        continue
                    for key, field in (("follower_count", "followers"),
                                       ("following_count", "following"),
                                       ("media_count", "posts")):
                        if not found[field]:
                            m = _re.search(r'"' + key + r'"\s*:\s*(\d+)', txt)
                            if m:
                                found[field] = int(m.group(1))
                    if all(found.values()):
                        break
            except Exception:
                pass
            return found

        # Exact profile counts first: the scroll target must be the real
        # number off the page's own GraphQL, never a rounded meta guess.
        _pre = await _scan_gql()
        try:
            expected_following = int((m_fing.group(1) if m_fing else "0").replace(",", ""))
        except Exception:
            expected_following = 0
        if _pre.get("following", 0) > 0:
            expected_following = _pre["following"]
        follow_cap.expected = int(expected_following or 0)

        # Count-first gate: same count + baseline on file = the dialog is
        # never even opened. Private accounts are never touched either.
        _cur_fing = _pre.get("following", 0)
        if not _cur_fing:
            try:
                _cur_fing = int((m_fing.group(1) if m_fing else "0").replace(",", ""))
            except Exception:
                _cur_fing = 0
        need_list = (
            not is_private
            and (not has_baseline or stored_following <= 0
                 or (_cur_fing > 0 and _cur_fing != stored_following))
        )

        following_list: list[str] = []
        _collected: set[str] = set()  # survives a mid-scroll crash (salvage)
        # Stories: read at the very end, by clicking the profile photo (see
        # _page_stories). Nothing after it touches the page's DOM, so a viewer
        # that paints over the profile can never disturb the harvest.
        _stories_list: list[dict] = []
        _story_ring = False
        # Function-scope flag: the return dict below always reports it, so it
        # MUST exist even when the dialog never opened (a missing init here
        # crashed every fallback check with UnboundLocalError).
        _stalled = False
        # (save record for the Cycle page is created in _check_inner, which
        # owns the commit that actually lands the following rows)
        pause_state = {"last": 0.0}
        if not need_list:
            pass  # count unchanged: list stays untouched this cycle
        else:
            try:
                await _slow_pause(pause_state)  # human beat before opening
                clicked = await _open_follow_dialog(page, pause_state)
                if not clicked:
                    _fallback_note(username, "following dialog did not open (click failed)")
                if clicked:
                    await _slow_pause(pause_state)  # let the list breathe first
                    _dstall = 0
                    _loader_grace = 0
                    _cfail = 0
                    _stalled = False
                    _off = 0
                    _wait_last = 0.0
                    # Page one: the dialog fetched it on open. Take every
                    # source at once — the response listener, JSON embedded in
                    # the document, and the DOM — so nothing can be missed.
                    try:
                        await follow_cap.settle(10.0, since=0.0)
                    except Exception:
                        pass
                    try:
                        await follow_cap.harvest_embedded(page)
                    except Exception:
                        pass
                    try:
                        _collected |= await _dlg_dom_names(page)
                    except Exception:
                        pass
                    _collected |= set(follow_cap.names)
                    _fallback_note(
                        username,
                        f"following opened · first page {len(_collected)} names"
                        + (f" · json pages {follow_cap.pages}" if follow_cap.pages else ""),
                    )
                    while True:
                        if beat is not None:
                            try:
                                beat()
                            except Exception:
                                pass
                        # Take everything Instagram has: the profile count is
                        # only a progress hint, never a stop button. Only the
                        # list's own end signal AND two quiet bursts end this:
                        # one stray payload must never close the harvest.
                        if follow_cap.end_signal and _dstall >= 2:
                            break
                        if _off >= 600:
                            break
                        if monitor_name:
                            _set_phase(monitor_name, "scroll")
                            _set_detail(
                                monitor_name,
                                f"scrolling following list… {len(_collected)}"
                                + (f"/{expected_following}" if expected_following else ""),
                            )
                            # Same digits on the "Live digits" card, not just
                            # the monitor chip.
                            try:
                                from .scheduler import STATUS as _ST

                                _ST.following_progress = {
                                    "monitor": monitor_name,
                                    "target": username,
                                    "fetched": len(_collected),
                                    "expected": int(expected_following or 0),
                                }
                            except Exception:
                                pass
                        _before = len(_collected)
                        _arr_before = follow_cap.last_arrival
                        _burst = False
                        try:
                            _burst = await _dlg_burst(page, follow_cap)
                        except Exception as _burst_exc:
                            _cfail += 1
                            _fallback_note(
                                username,
                                f"scroll burst {_cfail}/3 failed at {len(_collected)}"
                                + f": {type(_burst_exc).__name__}: {_burst_exc}",
                            )
                            if _cfail >= 3:
                                # A closed dialog is not an empty list. Reopen
                                # it and keep going — names are deduped, so the
                                # re-fetched opening pages cost nothing.
                                if await _dlg_box(page) is None and await _open_follow_dialog(page, pause_state):
                                    _fallback_note(
                                        username,
                                        f"following dialog reopened at {len(_collected)} names",
                                    )
                                    _cfail = 0
                                    _dstall = 0
                                    await asyncio.sleep(_dlg_pause(pause_state, 3.0, 6.0))
                                    continue
                                _stalled = True
                                break
                            await asyncio.sleep(4.0 + random.random() * 5.0)
                            continue
                        _cfail = 0
                        if not _burst and await _dlg_box(page) is None:
                            if await _open_follow_dialog(page, pause_state):
                                _fallback_note(
                                    username,
                                    f"following dialog reopened at {len(_collected)} names",
                                )
                                _dstall = 0
                                await asyncio.sleep(_dlg_pause(pause_state, 3.0, 6.0))
                                continue
                        # A request was on the wire: the burst already stopped
                        # scrolling. Wait for the JSON and take it.
                        try:
                            await follow_cap.settle(20.0, since=_arr_before)
                        except Exception:
                            pass
                        try:
                            _collected |= await _dlg_dom_names(page)
                        except Exception:
                            pass
                        _collected |= set(follow_cap.names)
                        _off += 1
                        if len(_collected) > _before:
                            _dstall = 0
                            _loader_grace = 0
                        else:
                            _dstall += 1
                            _set_detail(
                                monitor_name,
                                f"end of list at {len(_collected)} · human retry {_dstall}/5 · checking for more names…",
                            )
                            if _dstall >= 5:
                                # Never call it finished while Instagram's
                                # spinner is up: let it load (5 windows max).
                                if await _dlg_loader(page) and _loader_grace < 5:
                                    _loader_grace += 1
                                    _set_detail(
                                        monitor_name,
                                        f"Instagram loader is up at {len(_collected)}"
                                        + (f"/{expected_following}" if expected_following else "")
                                        + " · letting it load…",
                                    )
                                    await asyncio.sleep(5.0 + random.random() * 4.0)
                                    _dstall = 1
                                    continue
                                _stalled = True
                                break
                            # Wake it like a person: read back up, wait, then
                            # come down again — a throttled pagination often
                            # sends the next batch after that pause.
                            _set_detail(
                                monitor_name,
                                f"list paused at {len(_collected)} · reading back up to wake it…",
                            )
                            try:
                                _wake = await asyncio.wait_for(
                                    page.evaluate(_DLG_WAKE_JS), timeout=45
                                )
                            except Exception:
                                _wake = None
                            if isinstance(_wake, dict) and not _wake.get("ok"):
                                _fallback_note(
                                    username,
                                    f"following wake: dialog gone at {len(_collected)}",
                                )
                            await asyncio.sleep(_dlg_pause(pause_state, 8.0, 20.0))
                            continue
                        # Take everything Instagram has: the profile count is
                        # only a progress hint, never a stop button. Only the
                        # list's own end signal AND two quiet bursts end this:
                        # one stray payload must never close the harvest.
                        if follow_cap.end_signal and _dstall >= 2:
                            break
                        # Admin's rule: once a page's data has been taken,
                        # rest 30-45s at random before touching the wheel
                        # again — never the same gap twice.
                        _w = round(random.uniform(30.0, 45.0), 1)
                        if _wait_last and abs(_w - _wait_last) < 3.0:
                            _w = round(min(45.0, _w + 4.7), 1)
                        _wait_last = _w
                        _hold = await _dlg_box(page)
                        _hx = _hy = None
                        if isinstance(_hold, dict):
                            _hx = float(_hold["sx"]) + float(_hold["sw"]) * random.uniform(0.3, 0.7)
                            _hy = float(_hold["sy"]) + float(_hold["sh"]) * random.uniform(0.3, 0.7)
                        _wait_t0 = time.monotonic()
                        _drifted = False
                        while time.monotonic() - _wait_t0 < _w:
                            await asyncio.sleep(
                                min(2.0, max(0.4, _w - (time.monotonic() - _wait_t0)))
                            )
                            if (
                                not _drifted
                                and _hx is not None
                                and time.monotonic() - _wait_t0 > _w * 0.5
                            ):
                                _drifted = True
                                try:
                                    await page.mouse.move(
                                        _hx + random.uniform(-6.0, 6.0),
                                        _hy + random.uniform(-6.0, 6.0),
                                        steps=2,
                                    )
                                except Exception:
                                    pass
                            if follow_cap.inflight > 0:
                                # Instagram prefetched while we rested: take it.
                                await follow_cap.settle(
                                    12.0, since=follow_cap.last_arrival
                                )
                        _collected |= set(follow_cap.names)
                    # Late arrivals: a page already on the wire when the loop
                    # stopped still belongs to this list. Drain it before
                    # deciding anything.
                    try:
                        await follow_cap.settle(8.0, since=follow_cap.last_arrival)
                    except Exception:
                        pass
                    try:
                        _collected |= await _dlg_dom_names(page)
                    except Exception:
                        pass
                    _collected |= set(follow_cap.names)
                    following_list = sorted(_collected)
                    follow_cap.close()
                    if _stalled:
                        # The list stopped growing: no more data is coming
                        # (Instagram caps big lists). Publish the stopped state
                        # so the page drops the ticking stopwatch and says what
                        # is really happening while the check saves what it got.
                        _got = len(following_list)
                        _exp = int(expected_following or 0)
                        _pct = int(_got * 100 / _exp) if _exp else 0
                        try:
                            from .scheduler import STATUS as _ST

                            _ST.following_progress = {
                                "monitor": monitor_name,
                                "target": username,
                                "fetched": _got,
                                "expected": _exp,
                                "pct": _pct,
                                "pages": follow_cap.pages,
                                "stalled": True,
                            }
                            _ST.phase_detail[monitor_name] = (
                                f"list stopped at {_got}/{_exp} ({_pct}%) · "
                                + f"{follow_cap.pages} pages · "
                                + ("IG end signal · " if follow_cap.end_signal else "")
                                + ("saving what we have…" if _pct >= 95
                                   else "too short to store · retry next cycle")
                            )
                        except Exception:
                            pass
                    await page.keyboard.press("Escape")
            except Exception as _dlg_exc:
                # Never silent: a dead dialog must not look like "Instagram had
                # nothing". Keep every name already seen — a crash mid-scroll
                # is not a reason to throw the harvest away.
                try:
                    following_list = sorted(_collected | set(follow_cap.names))
                except Exception:
                    following_list = sorted(_collected)
                try:
                    await page.keyboard.press("Escape")
                except Exception:
                    pass
                _fallback_note(
                    username,
                    f"following dialog failed at {len(following_list)}"
                    + (f"/{expected_following}" if expected_following else "")
                    + f": {type(_dlg_exc).__name__}: {_dlg_exc}",
                )

        # Never trim the list to the profile count: if Instagram returned
        # more names than the header shows, those are still real follows.

        grid_posts = []
        try:
            grid_posts = await page.evaluate("""() => {
                const bad = (el) => {
                    let p = el, d = 0;
                    while (p && d < 8) {
                        const t = (p.innerText || '').split('\\n')[0] || '';
                        if (/suggested|explore|recommended/i.test(t)) return true;
                        p = p.parentElement; d++;
                    }
                    return false;
                };
                const anchors = Array.from(document.querySelectorAll('main a[href*="/p/"], main a[href*="/reel/"]'));
                return anchors.filter(a => !bad(a)).slice(0, 9).map(a => {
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

        # Private with zero visible posts: the grid is provably empty, so
        # the deep scroll and harvest are skipped outright (following is
        # already gated off for private above). Private WITH posts still
        # scrolls normally — the monitor may follow them.
        _vis_posts = 0
        try:
            _vis_posts = int((_pre or {}).get("posts") or 0) or int((m_posts.group(1) if m_posts else "0").replace(",", ""))
        except Exception:
            _vis_posts = 0
        _skip_grid = bool(is_private and _vis_posts <= 0)
        if _skip_grid:
            # Private + empty grid: nothing to harvest — but observe like a
            # human (30-60s, random cursor, small scrolls) so the page fully
            # loads and counts settle. Never a rushed in-and-out.
            try:
                import random as _orand

                from .human import pause as _opause

                _budget = _orand.uniform(30.0, 60.0)
                _spent = 0.0
                _vp = await page.evaluate(
                    "() => ({w: window.innerWidth || 1280, h: window.innerHeight || 800})"
                ) or {}
                _vw = int((_vp or {}).get("w") or 1280)
                _vh = int((_vp or {}).get("h") or 800)
                while _spent < _budget:
                    try:
                        await page.mouse.move(
                            _orand.uniform(0.1, 0.9) * _vw,
                            _orand.uniform(0.15, 0.85) * _vh,
                        )
                    except Exception:
                        pass
                    try:
                        await page.evaluate(
                            "() => window.scrollBy(0, %d)" % int(_orand.uniform(-300, 500))
                        )
                    except Exception:
                        pass
                    _spent += await _opause("priv-observe", 8.0, 15.0)
            except Exception:
                pass
            grid_detail = []
            grid_posts = []
            exact = await _scan_gql()
            return {
                "posts": posts,
                "followers": m_fol.group(1) if m_fol else "—",
                "following": m_fing.group(1) if m_fing else "—",
                "exact_followers": int(exact.get("followers") or 0),
                "exact_following": int(exact.get("following") or 0),
                "exact_posts": int(exact.get("posts") or 0),
                "bio": clean_bio[:500],
                "pic": (pic or "")[:1000],
                "following_list": following_list,
                "grid_posts": [],
                "grid_detail": [],
                "is_private": is_private,
            }
        # (random distance, random 3-8s beat, occasional re-read upward) so
        # the grid XHRs deliver every item with its real taken_at. Pinned
        # old posts are filtered later BY TIMING, never by position.
        # Depth-aware: the count-diff tells how many new posts to expect —
        # scroll until they ALL load. No early surrender on stalls; a slow
        # network just means slower scrolls, never a partial harvest.
        try:
            from .human import pause as _gpause, roll as _groll

            _need_new = 0
            try:
                _exact_pre = int((_pre or {}).get("posts") or 0)
                if stored_posts > 0 and _exact_pre > stored_posts:
                    _need_new = _exact_pre - stored_posts
            except Exception:
                _need_new = 0
            # Coverage proof: keep scrolling until ALL THREE anchor posts
            # show in the DOM (new pinned on top and old pinned later both
            # resolve by this — the line is known territory, not a number).
            _anchors = [str(c or "") for c in (anchor_codes or []) if c]
            _want_anchors = _need_new + 40 if _need_new > 0 else 0
            _max_rounds = 60 if (_need_new > 0 or _anchors) else 30
            _seen_counts: list[int] = []
            _stall = 0
            for _round in range(_max_rounds):
                if beat is not None:
                    try:
                        beat()
                    except Exception:
                        pass
                _dist = int(_groll("grid-dist", 600.0, 1200.0))
                await page.evaluate(f"() => window.scrollBy(0, {_dist})")
                await _gpause("grid-beat", 3.0, 8.0)
                if _groll("grid-up", 0.0, 1.0) < 0.22:
                    await page.evaluate(
                        f"() => window.scrollBy(0, -{int(_groll('grid-up-dist', 150.0, 400.0))})"
                    )
                    await _gpause("grid-reread", 3.0, 6.0)
                if _anchors and _round % 2 == 1:
                    try:
                        _found = await page.evaluate(
                            """(codes) => codes.filter(c => document.querySelector(
                                'main a[href*="/p/' + c + '"], main a[href*="/reel/' + c + '"]'
                            )).length""",
                            _anchors,
                        )
                        if int(_found or 0) >= len(_anchors):
                            break  # all three anchors in sight: line reached
                    except Exception:
                        pass
                _n = await page.evaluate(
                    """() => document.querySelectorAll('main a[href*="/p/"], main a[href*="/reel/"]').length"""
                )
                _seen_counts.append(int(_n or 0))
                if _want_anchors > 0 and _seen_counts[-1] >= _want_anchors:
                    break  # every expected post (plus margin) is loaded
                if len(_seen_counts) >= 4 and _seen_counts[-1] <= max(_seen_counts[:-1]):
                    _stall += 1
                    if _stall >= 8:
                        break
                else:
                    _stall = 0
            await _gpause("grid-settle", 8.0, 12.0)  # let the last XHR land
        except Exception:
            pass

        # Harvest (code, taken_at, caption, kind) from the grid XHR bodies
        # with a real JSON walk — regex lies across nesting levels.
        grid_detail: list[dict] = []
        try:
            import json as _json

            def _walk(_o):
                if isinstance(_o, dict):
                    _code = _o.get("code")
                    _ts = _o.get("taken_at")
                    if isinstance(_code, str) and _code and isinstance(_ts, int) and _ts > 0:
                        _pt = str(_o.get("product_type") or "")
                        _mt = _o.get("media_type")
                        _cap = _o.get("caption")
                        _captext = ""
                        if isinstance(_cap, dict):
                            _captext = str(_cap.get("text") or "")
                        elif isinstance(_cap, str):
                            _captext = _cap
                        _imgu = ""
                        try:
                            _cands = (_o.get("image_versions2") or {}).get("candidates") or []
                            _imgu = str((_cands[0] or {}).get("url") or "")
                        except Exception:
                            _imgu = ""
                        _pinned = bool(_o.get("timeline_pinned_user_ids"))
                        _own = ""
                        try:
                            _u = _o.get("user") or {}
                            _ow = _o.get("owner") or {}
                            _own = str(
                                (_u.get("username") if isinstance(_u, dict) else "")
                                or ((_ow.get("username") if isinstance(_ow, dict) else ""))
                                or "").lower()
                        except Exception:
                            _own = ""
                        yield {"code": _code, "taken_at": _ts,
                               "caption": _captext[:500], "img": _imgu[:1000],
                               "owner": _own, "pinned": _pinned,
                               "is_reel": ("clips" in _pt) or (_mt == 2)}
                    for _v in _o.values():
                        yield from _walk(_v)
                elif isinstance(_o, list):
                    for _v in _o:
                        yield from _walk(_v)

            for _resp in gql_seen:
                try:
                    _txt = await _resp.text()
                except Exception:
                    continue
                if '"taken_at"' not in _txt or '"code"' not in _txt:
                    continue
                try:
                    _data = _json.loads(_txt)
                except Exception:
                    continue
                grid_detail.extend(_walk(_data))
        except Exception:
            pass

        # Owner proof: one shortcode lives on exactly ONE account. The XHR
        # firehose carries suggested-feed posts from strangers, so an item
        # counts only with owner == this profile, or (owner unknown) its code
        # sitting in THIS page's own DOM grid. Everything else is dropped.
        try:
            _dom_codes: set[str] = set()
            _all_anchors = await page.evaluate("""() => {
                const bad = (el) => {
                    let p = el, d = 0;
                    while (p && d < 8) {
                        const t = (p.innerText || '').split('\\n')[0] || '';
                        if (/suggested|explore|recommended/i.test(t)) return true;
                        p = p.parentElement; d++;
                    }
                    return false;
                };
                const anchors = Array.from(document.querySelectorAll('main a[href*="/p/"], main a[href*="/reel/"]'));
                return anchors.filter(a => !bad(a)).slice(0, 120).map(a => a.href || '');
            }""") or []
            for _h in _all_anchors:
                _mm = _re.search(r"/(?:p|reel)/([A-Za-z0-9_-]+)", str(_h or ""))
                if _mm:
                    _dom_codes.add(_mm.group(1))
        except Exception:
            _dom_codes = set()
        _me = (username or "").strip().lower()
        _kept: list[dict] = []
        for _d in grid_detail:
            _ow = str(_d.get("owner") or "")
            if _ow == _me or (not _ow and str(_d.get("code") or "") in _dom_codes):
                _kept.append(_d)
        grid_detail = _kept

        # Stories last: the ring around the profile photo is the only honest
        # signal left (the JSON API is throttled), so a person clicks the photo
        # at a random point and a random moment and reads the viewer's own
        # payload. Private accounts are skipped, same rule as the list.
        if not is_private:
            try:
                # The admin's order: open the page, take 10-15 seconds to read
                # everything (photo, counts, bio), and only then look at the
                # story ring — never click on a page that is still painting.
                await asyncio.sleep(random.uniform(10.0, 15.0))
                if monitor_name:
                    _set_detail(monitor_name, "checking stories…")
                _stories_list, _story_ring, _story_info = await _page_stories(
                    page, username, beat=beat
                )
                if monitor_name:
                    _set_detail(
                        monitor_name,
                        f"stories {len(_stories_list)}"
                        + (f"/{_story_info.get('segments')}"
                           if _story_info.get("segments") else "")
                        + (f" · next {_story_info.get('steps')}"
                           if _story_info.get("steps") else "")
                        + (" · ring yes" if _story_ring else "")
                        + " · done",
                    )
            except Exception as _st_exc:
                _fallback_note(username, f"stories failed: {type(_st_exc).__name__}: {_st_exc}")

        # Exact digits like the profile shows: re-scan after all scrolling.
        exact = await _scan_gql()

        return {
            "posts": posts,
            "followers": m_fol.group(1) if m_fol else "—",
            "following": m_fing.group(1) if m_fing else "—",
            "exact_followers": int(exact.get("followers") or 0),
            "exact_following": int(exact.get("following") or 0),
            "exact_posts": int(exact.get("posts") or 0),
            "bio": clean_bio[:500],
            "pic": (pic or "")[:1000],
            "following_list": following_list,
            "scroll_stalled": _stalled,
            "follow_pages": follow_cap.pages,
            "follow_end_signal": follow_cap.end_signal,
            "grid_posts": grid_posts,
            "grid_detail": grid_detail,
            "is_private": is_private,
            "stories": _stories_list,
            "story_ring": _story_ring,
        }
    except Exception:
        # Never silent: a swallowed error here looks like "Instagram gave
        # nothing" and made big accounts fail in under a second.
        try:
            import traceback as _tb

            with open("/tmp/fb_err.log", "a") as _fh:
                _fh.write(f"\n=== {username} ===\n" + _tb.format_exc())
        except Exception:
            pass
        return None
    finally:
        try:
            await page.close()
        except Exception:
            pass


async def check_one(monitor_name: str, target_username: str, beat=None) -> str:
    try:
        return await asyncio.wait_for(
            _check_inner(monitor_name, target_username, beat), timeout=CHECK_TIMEOUT_SEC
        )
    except asyncio.TimeoutError:
        _note_fail(monitor_name, transient=True)
        try:
            from ..db import SessionLocal
            from ..models import Target

            _db = SessionLocal()
            try:
                _t = _db.query(Target).filter_by(username=target_username.strip().lower()).first()
                if _t is not None:
                    _t.last_activity = f"Check timed out after {CHECK_TIMEOUT_SEC // 60} min, retry next cycle"
                    _db.commit()
            finally:
                _db.close()
        except Exception:
            pass
        return f"{target_username}: timeout after {CHECK_TIMEOUT_SEC}s"
    except Exception as exc:  # noqa: BLE001 — scheduler must never crash
        _note_fail(monitor_name, transient=True)
        return f"{target_username}: error {type(exc).__name__}"


def _note_fail(monitor_name: str, transient: bool = False) -> None:
    if transient:
        _fail_count[monitor_name] = _fail_count.get(monitor_name, 0) + 1
        if _fail_count[monitor_name] >= 3:
            _arm_backoff(monitor_name, 15)


async def _store_avatar(ctx, tuname: str, pic_url: str, current: str) -> str:
    """Avatar that never expires: download to /media, skip when unchanged.

    Raw Instagram CDN URLs carry expiring signatures, so storing them raw
    breaks Watchlist pictures within days. Private accounts get the same
    treatment — the API returns their DP too.
    """
    import re as _re

    if not pic_url:
        return current or ""
    from .detect import extract_photo_id

    new_id = extract_photo_id(pic_url)
    cur = current or ""
    tag = _re.sub(r"[^0-9A-Za-z_]", "", new_id)[:30]
    if cur.startswith("/media/") and tag and tag in cur:
        return cur
    if ctx is not None and tag:
        try:
            from .media_store import save_image

            safe_user = _re.sub(r"[^0-9A-Za-z_]", "_", tuname)[:40]
            saved = await save_image(ctx.request, pic_url, f"avatar_{safe_user}_{tag}")
            if saved:
                return f"/media/{saved}"
        except Exception:
            pass
    if cur == pic_url:
        return cur
    return pic_url[:1000]


MIN_AVATAR_BYTES = 2048  # smaller = page/photo didn't load, not a change
DHASH_SAME_MAX = 2  # hamming distance: same photo, different size/encode


async def _avatar_bytes(ctx, url: str) -> bytes:
    if not url or ctx is None:
        return b""
    from .media_store import MAX_FILE_BYTES, is_safe_remote_url, public_get

    if not await asyncio.to_thread(is_safe_remote_url, url):
        return b""
    try:
        resp = await public_get(ctx.request, url)
        if resp is None or resp.status != 200:
            return b""
        body = await resp.body()
        if not body or len(body) > MAX_FILE_BYTES:
            return b""
        return body
    except Exception:
        return b""


async def _avatar_decision(db, target, tuname: str, pic_url: str, ctx) -> tuple[bool, str, str]:
    """Strict photo-change gate. Returns (changed, old_path, new_path).

    Rules: no download (or < 2KB bytes, or undecodable) = page didn't load,
    so NO event and NO state change. First sighting only baselines silently.
    A new image must appear on TWO consecutive checks before a change is
    alleged. The old /media file stays on disk as the backup.
    """
    from .detect import dhash_bytes, dhash_distance

    old_path = target.avatar_url or ""
    if not pic_url:
        return False, old_path, old_path
    body = await _avatar_bytes(ctx, pic_url)
    if len(body) < MIN_AVATAR_BYTES:
        return False, old_path, old_path
    h = dhash_bytes(body)
    if not h:
        return False, old_path, old_path
    confirmed = target.avatar_hash or ""
    pending = target.avatar_pending or ""
    if not confirmed:
        target.avatar_hash = h  # silent baseline, never an event
        target.avatar_pending = ""
        if not old_path.startswith("/media/"):
            target.avatar_url = await _store_avatar(ctx, tuname, pic_url, old_path)
        return False, old_path, target.avatar_url or old_path
    if dhash_distance(h, confirmed) <= DHASH_SAME_MAX:
        target.avatar_pending = ""
        return False, old_path, old_path
    if pending and dhash_distance(h, pending) <= DHASH_SAME_MAX:
        new_path = await _store_avatar(ctx, tuname, pic_url, old_path)
        target.avatar_hash = h
        target.avatar_pending = ""
        target.avatar_url = new_path
        return True, old_path, new_path
    target.avatar_pending = h  # first sighting: watch, don't allege
    return False, old_path, old_path


async def _check_inner(monitor_name: str, target_username: str, beat=None) -> str:
    from ..db import SessionLocal
    from ..models import AppLog, Detection, FollowingLink, MediaItem, Monitor, ProfileCheck, Target

    tuname = target_username.strip().lower()
    if not valid_handle(tuname):
        return f"{tuname}: invalid username, skipped"

    db = SessionLocal()
    # Set only after the following list is really stored (inside the big
    # try below); published after the commit so the Cycle page can show a true
    # "saved" line. Initialised here because a missing init would raise
    # UnboundLocalError on every check that stores no following list.
    _save_rec: tuple[int, int] | None = None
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
            _set_phase(monitor_name, "session")
            _set_detail(monitor_name, "opening the saved browser session…")
            # Dead sessions must flip status at once — API 429s mask the
            # logout, so prove login with one cheap homepage probe (cached
            # 30 min per monitor) before burning API calls.
            if _session_ok_until.get(monitor_name, 0.0) < time.time():
                _set_phase(monitor_name, "login")
                _set_detail(monitor_name, "verifying the Instagram login…")
                wall = await _probe_login_wall(ctx)
                if wall:
                    raise IgAuthError("Instagram session expired (login wall)")
                if wall is False:
                    _session_ok_until[monitor_name] = time.time() + SESSION_PROBE_TTL
            _set_phase(monitor_name, "profile")
            _set_detail(monitor_name, "reading profile…")
            # Big account with no baseline yet: 40+ JSON pages in a row is
            # exactly the burst that earns a 429. Harvest the first following
            # list with the human page scroll instead — one page load, slow
            # random scrolling, live digits on screen. (Routed through the
            # existing rate-limit handler so there is one code path only.)
            _has_base_now = db.query(FollowingLink).filter_by(target_id=target.id).count() > 0
            if not _has_base_now and parse_count(target.following or "") >= 300:
                raise IgRateLimit("large first baseline: using human page scroll")
            try:
                fresh = await fetch_profile(ctx, tuname)
            except IgNotFound:
                return _mark_missing(db, target, monitor, monitor_name, tuname)
            if not fresh.uid:
                return f"{tuname}: empty profile response"
            _set_detail(
                monitor_name,
                f"followers {_short(fresh.followers)} · following {_short(fresh.following)}"
                f" · posts {_short(fresh.media_count)}",
            )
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
                events.append((ev, _profile_link(fresh.username), ""))
            # Photo change: hash-gated (two consecutive sightings). The old
            # /media file stays on disk as the backup.
            changed, old_av, new_av = await _avatar_decision(db, target, tuname, fresh.pic_url, ctx)
            if changed:
                events.append((Event(
                    type="Profile update",
                    detail="Profile photo changed",
                    caption="New profile photo detected. Old photo saved for comparison.",
                    old=old_av[:1000],
                    new=new_av[:1000],
                ), _profile_link(fresh.username), new_av))

            target.status = "private" if fresh.is_private else "active"
            if not fresh.is_private:
                _set_phase(monitor_name, "posts")
                await _check_feed(db, target, monitor_name, fresh, ctx, events, beat)
            # Exact digits, public AND private: web_profile_info returns real
            # counts even for private accounts. Zero stays "—" for private
            # (hidden) but shows as 0 for public (genuinely empty).
            # The count the UI shows right now. If it moves, say so even when no
            # name list is fetched on this path (a capped list proves nothing,
            # the count is still a fact).
            _api_prev_fing = parse_count(target.following or "")
            if fresh.is_private:
                if fresh.media_count > 0:
                    target.posts = fresh.media_count
                target.followers = str(fresh.followers) if fresh.followers > 0 else "—"
                target.following = str(fresh.following) if fresh.following > 0 else "—"
            else:
                target.posts = fresh.media_count
                target.followers = str(max(0, fresh.followers))
                target.following = str(max(0, fresh.following))
                target.bio = (fresh.bio or "")[:500]
            # Avatar (public AND private) is handled by _avatar_decision above.
            # The list (if any) is fetched later on this path, so say nothing
            # about it here instead of guessing.
            _api_move = _count_move_detail(
                _api_prev_fing, parse_count(target.following or "")
            )
            if _api_move:
                events.append((Event(
                    type="Following change",
                    detail=_api_move,
                    caption=_api_move,
                ), _profile_link(fresh.username), ""))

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
                    taken_at=getattr(ev, "taken_at", 0) or 0,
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
            _dropped = _prune_storage(db, target)  # latest 3 posts + current following only
            db.commit()
            _delete_pruned_files(_dropped, db)  # disk goes only after the commit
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
                _stored_fing = parse_count(target.following or "")
                _has_base = db.query(FollowingLink).filter_by(target_id=target.id).count() > 0
                _anchor_codes: list[str] = []
                try:
                    import json as _ajson

                    if target.last_post_code:
                        _anchor_codes.append(str(target.last_post_code))
                    for _tc, _tt in (_ajson.loads(target.anchor_trail or "[]") or []):
                        if _tc:
                            _anchor_codes.append(str(_tc))
                except Exception:
                    pass
                fb = await _page_fallback(
                    ctx, tuname,
                    stored_following=_stored_fing if _stored_fing >= 0 else 0,
                    has_baseline=_has_base,
                    stored_posts=target.posts or 0,
                    anchor_codes=_anchor_codes[:3],
                    beat=beat,
                    monitor_name=monitor_name,
                )
            except IgAuthError:
                raise  # proven dead session: must reach the handler below,
                # not dissolve into "rate limited"
            except Exception:
                fb = None
            if fb:
                try:
                    events_list: list[str] = []
                    # The count the UI shows *before* this check. If it moves,
                    # that is worth saying on its own — the name list often
                    # cannot prove it (Instagram hides the tail of big lists).
                    _prev_fing = parse_count(target.following or "")
                    _fired_names = False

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

                    # 1. Profile Photo Change Detection (Bio tracking disabled per user request).
                    # Hash-gated: same strict rules as the API path — half-loaded
                    # pages and CDN URL variants never allege a change.
                    curr_pic = fb.get("pic") or ""
                    changed, old_av, new_av = await _avatar_decision(db, target, tuname, curr_pic, ctx)
                    if changed:
                        db.add(Detection(
                            account=tuname,
                            type="Profile update",
                            detail="Profile photo changed",
                            caption="New profile photo detected. Old photo saved for comparison.",
                            link=_profile_link(tuname),
                            media_url=new_av[:1000],
                            old_text=old_av[:1000],
                            new_text=new_av[:1000],
                        ))
                        events_list.append("Photo changed")

                    # 2. Stories. The page path reads every active frame from
                    # the viewer's own payload (the API is throttled). A frame
                    # already stored never re-fires, a frame older than the
                    # watch start was never "new" to the user, and a frame past
                    # the 24h window is not a live story — see
                    # `_store_story_frames` for the rules.
                    try:
                        from datetime import datetime as _dt3
                        from datetime import timezone as _tz3

                        _st = fb.get("stories")
                        if fb.get("story_ring") and not _st:
                            # The ring said there is a live story, but Instagram
                            # handed us nothing: say it out loud instead of
                            # looking like "no story today".
                            events_list.append("Story ring seen but no frames returned")
                        if isinstance(_st, list):
                            _watch_ts = int(
                                (target.created_at or _dt3.now(_tz3.utc)).timestamp()
                            )
                            _new_stories = await _store_story_frames(
                                db, target, tuname, _st, ctx.request, _watch_ts
                            )
                            for _ in range(_new_stories):
                                events_list.append("1 new story")
                    except Exception as _st_err:
                        _fallback_note(
                            tuname,
                            f"story handling failed: {type(_st_err).__name__}: {_st_err}",
                        )

                    # 3. Grid Comparison with honest gap-fill.
                    # Rule: timing decides, never position. Pinned old posts
                    # die by taken_at, not by grid slot. Every grid item
                    # carries its REAL upload time from the page's own XHR:
                    #   - predates watch start  -> silent track (was never ours)
                    #   - older than tracked max -> silent track (already had it)
                    #   - otherwise -> fire 1-1 with the TRUE upload date.
                    # No taken_at (DOM-only sighting) fires only post-baseline.
                    curr_posts = fb.get("posts") or 0
                    grid_posts = fb.get("grid_posts") or []
                    try:
                        import time as _t2
                        from datetime import datetime as _dtg
                        from datetime import timezone as _tzg

                        _rows = db.query(MediaItem).filter_by(target_id=target.id).all()
                        _known_ts = {(m.shortcode or "").strip(): (m.taken_at or 0) for m in _rows if (m.shortcode or "").strip()}
                        _has_rows = len(_rows) > 0
                        _max_ts = max(_known_ts.values()) if _known_ts else 0
                        try:
                            _watch_start = int((target.created_at or _dtg.now(_tzg.utc)).timestamp())
                        except Exception:
                            _watch_start = 0
                        # Anchor = last post we ever accepted (code + its time).
                        # Count-first fast path: same exact count + anchor set =
                        # grid stays untouched this cycle. Otherwise the anchor
                        # is the line: only strictly newer timestamps fire.
                        # Pinned old posts die here by TIME, never by position.
                        _anchor_at = target.last_post_at or 0
                        _anchor_code = target.last_post_code or ""
                        try:
                            _cur_posts = int(fb.get("exact_posts") or 0) or int(fb.get("posts") or 0)
                        except Exception:
                            _cur_posts = 0
                        if _anchor_at > 0 and _cur_posts > 0 and _cur_posts == (target.posts or 0):
                            events_list.append("Post count unchanged · grid untouched")
                            fb = {**fb, "grid_detail": [], "grid_posts": []}
                        _new_after = max(_anchor_at, _max_ts) if (_anchor_at > 0 or _has_rows) else _watch_start
                        _top_code, _top_ts = _anchor_code, _anchor_at
                        _hold_posts = False  # set when grid came up short: retry, don't advance count
                        _detail = fb.get("grid_detail") or []
                        grid_posts = fb.get("grid_posts") or []
                        _seen_d: set[str] = set()
                        _dedup: list[dict] = []
                        for _d in sorted(_detail, key=lambda d: (d.get("taken_at") or 0)):
                            _c = str(_d.get("code") or "").strip()
                            if not _c or _c in _seen_d:
                                continue
                            _seen_d.add(_c)
                            _dedup.append(_d)
                        _fired = 0
                        for _d in _dedup:
                            _code = str(_d.get("code") or "").strip()
                            _ts = int(_d.get("taken_at") or 0)
                            _is_reel = bool(_d.get("is_reel"))
                            _link = f"{BASE}/reel/{_code}/" if _is_reel else f"{BASE}/p/{_code}/"
                            _cap = str(_d.get("caption") or "")
                            _prev_ts = _known_ts.get(_code)
                            if _prev_ts:
                                if _ts > _top_ts:
                                    _top_code, _top_ts = _code, _ts
                                continue  # dated already: nothing to allege
                            if _ts > _top_ts:
                                _top_code, _top_ts = _code, _ts
                            if _ts <= 0:
                                # Undatable sighting: track silently once, never fire.
                                if _code not in _known_ts:
                                    db.add(MediaItem(
                                        target_id=target.id, media_pk=f"code_{_code}",
                                        kind="reel" if _is_reel else "post",
                                        shortcode=_code, permalink=_link,
                                        caption=_cap[:2000], image_url="",
                                    ))
                                    _known_ts[_code] = 0
                                continue
                            if _ts < _new_after:
                                # At or before the anchor: pinned-old or already
                                # had — stamp timing silently, never an event.
                                _old_row = db.query(MediaItem).filter_by(
                                    target_id=target.id, shortcode=_code).first()
                                if _old_row is not None:
                                    _old_row.taken_at = _ts
                                else:
                                    db.add(MediaItem(
                                        target_id=target.id, media_pk=f"code_{_code}",
                                        kind="reel" if _is_reel else "post",
                                        shortcode=_code, permalink=_link,
                                        caption=_cap[:2000], image_url="",
                                        taken_at=_ts,
                                    ))
                                _known_ts[_code] = _ts
                                if _ts > _max_ts:
                                    _max_ts = _ts
                                continue
                            _up = _dtg.fromtimestamp(_ts, tz=IST).strftime("%d %b %Y")
                            _detail_txt = (
                                f"New {'reel' if _is_reel else 'post'} published · {_code[:16]}"
                                f" · uploaded {_up}"
                            )
                            db.add(Detection(
                                account=tuname,
                                type="New reel" if _is_reel else "New post",
                                detail=_detail_txt,
                                caption=(_cap or "New post detected on profile grid.")[:2000],
                                link=_link,
                                media_url="",
                                taken_at=_ts,
                            ))
                            _fired += 1
                            events_list.append(f"1 new {'reel' if _is_reel else 'post'} ({_up})")
                            _heal = db.query(MediaItem).filter_by(
                                target_id=target.id, shortcode=_code).first()
                            if _heal is not None:
                                _heal.taken_at = _ts  # undated baseline row learns its real time
                            else:
                                db.add(MediaItem(
                                    target_id=target.id, media_pk=f"code_{_code}",
                                    kind="reel" if _is_reel else "post",
                                    shortcode=_code, permalink=_link,
                                    caption=_cap[:2000], image_url="",
                                    taken_at=_ts,
                                ))
                            _known_ts[_code] = _ts
                            if _ts > _max_ts:
                                _max_ts = _ts
                        # DOM anchors without XHR timing: post-baseline only.
                        _grid = []
                        _seen_codes = set()
                        import re as _re2

                        for g in grid_posts:
                            _link = (g.get("link") or "").strip()
                            _m = _re2.search(r"/(?:p|reel)/([A-Za-z0-9_-]+)", _link)
                            if not _m:
                                continue
                            _code = _m.group(1)
                            if _code in _seen_codes or _code in _known_ts:
                                continue
                            _seen_codes.add(_code)
                            _grid.append((
                                _code, _link,
                                (g.get("alt") or ""), bool(g.get("is_reel")) or ("/reel/" in _link),
                            ))
                        for _code, _link, _cap, _is_reel in _grid:
                            if _code in _known_ts:
                                continue
                            if _max_ts > 0:
                                # XHR missed it but dated baseline exists:
                                # genuinely new sighting, no upload date to claim.
                                db.add(Detection(
                                    account=tuname,
                                    type="New reel" if _is_reel else "New post",
                                    detail=f"New {'reel' if _is_reel else 'post'} published · {_code[:16]} · spotted {datetime.now(IST).strftime('%d %b %Y')}",
                                    caption=(_cap or "New post detected on profile grid.")[:2000],
                                    link=_link,
                                    media_url="",
                                ))
                                events_list.append(f"1 new {'reel' if _is_reel else 'post'} (spotted)")
                                _fired += 1
                            db.add(MediaItem(
                                target_id=target.id, media_pk=f"code_{_code}",
                                kind="reel" if _is_reel else "post",
                                shortcode=_code, permalink=_link,
                                caption=(_cap or "")[:2000], image_url="",
                            ))
                            _known_ts[_code] = 0
                        # Anchor the newest THREE seen posts: next cycle scrolls
                        # until all three are in sight. Pinned-old (and old
                        # pinned later) can never resurface past this line.
                        if _top_ts > (target.last_post_at or 0) and _top_code:
                            target.last_post_code = _top_code[:32]
                            target.last_post_at = _top_ts
                        try:
                            import json as _ajson2

                            # Trail = newest THREE NON-PINNED posts. A pinned
                            # post sits on top forever, so it can never prove
                            # coverage — yet a NEW pinned post still fires by
                            # its timestamp (position never decides).
                            _pinned_now = {_dd.get("code") for _dd in _dedup if _dd.get("pinned")}
                            _ranked = sorted(
                                ((c, t) for c, t in _known_ts.items()
                                 if t > 0 and c not in _pinned_now),
                                key=lambda kv: kv[1], reverse=True,
                            )[:3]
                            if _ranked:
                                target.last_post_code = _ranked[0][0][:32]
                                target.last_post_at = _ranked[0][1]
                                target.anchor_trail = _ajson2.dumps(
                                    [[c[:32], t] for c, t in _ranked[1:3]])
                        except Exception:
                            pass
                        # Reconcile: count said N new, we fired M. Fewer means
                        # the scroll didn't reach — keep the OLD stored count
                        # so next cycle retries instead of missing them forever.
                        _diff = _cur_posts - (target.posts or 0) if (_anchor_at > 0 and _cur_posts > 0) else 0
                        if _diff > 0 and _fired < _diff:
                            _hold_posts = True  # count stays: next cycle retries the rest
                            events_list.append(f"Partial grid: {_fired}/{_diff} new captured, rest next cycle")
                    except Exception:
                        pass

                    # 4. Following List Changes — STRICT: same rules as the API
                    # path. Count first, scroll to the very end, store the
                    # usernames; compare full new list vs full old list, and
                    # never allege from a partial scroll.
                    fresh_following = fb.get("following_list") or []
                    total_fing = 0  # filled below when the page gave a list
                    if fresh_following:
                        last_links = db.query(FollowingLink).filter_by(target_id=target.id).all()
                        active_links = [l for l in last_links if not l.removed]
                        # Expected = exact page count first, rounded meta parsed
                        # second. Unknown (0) = no verdict possible, ever.
                        try:
                            total_fing = int(fb.get("exact_following") or 0)
                            if total_fing <= 0:
                                total_fing = parse_count(str(fb.get("following") or ""))
                                if total_fing < 0:
                                    total_fing = 0
                        except Exception:
                            total_fing = 0

                        # 95% is the bar, first list or refresh (see the helper).
                        # Below it we store NOTHING and say why — never a half
                        # list dressed up as truth.
                        _ok_list = _baseline_acceptable(len(fresh_following), total_fing)
                        if not _ok_list:
                            # Partial scroll: fiction risk. Save nothing, fire
                            # nothing, cool down, retry next cycle. The reason
                            # is recorded so the admin always knows WHY.
                            _follow_cooldown_until[target.id] = time.time() + 3600
                            _follow_suspect.pop(target.id, None)
                            _pct = (
                                int(len(fresh_following) * 100 / total_fing)
                                if total_fing else 0
                            )
                            events_list.insert(
                                0,
                                f"Following list too short ({len(fresh_following)}/{total_fing or '?'}"
                                + (f" · {_pct}%" if total_fing else "")
                                + (" · Instagram stopped sending names "
                                   "after 3 retries · no loader, no new names" if fb.get("scroll_stalled") else "")
                                + "), not stored · retry next cycle"
                            )
                            # A durable line per cycle: the live digits reset
                            # when the cycle ends, so without this nobody can
                            # tell afterwards how much of the list came back.
                            db.add(AppLog(
                                tone="warn",
                                message=(
                                    f"{tuname} · following list too short "
                                    f"({len(fresh_following)}/{total_fing or '?'}"
                                    + (f" · {_pct}%" if total_fing else "")
                                    + (f" · {fb.get('follow_pages')} json pages"
                                       if fb.get("follow_pages") else "")
                                    + (" · Instagram stopped sending names "
                                       "after 3 retries · no loader, no new names" if fb.get("scroll_stalled") else "")
                                    + " · not stored, retry next cycle"
                                )[:500],
                            ))
                        else:
                            fresh_users: dict[str, str] = {}
                            for u in fresh_following:
                                if valid_handle(u):
                                    fresh_users.setdefault(u.lower(), u)
                            if not active_links:
                                # First complete list ever: baseline only.
                                for k, u in fresh_users.items():
                                    db.add(FollowingLink(target_id=target.id, followed_pk=k, followed_username=u))
                                if total_fing and len(fresh_users) < total_fing:
                                    events_list.append(
                                        f"Following baseline: {len(fresh_users)} tracked "
                                        f"({total_fing} on page, {total_fing - len(fresh_users)} hidden by Instagram)"
                                        + (f" · {fb.get('follow_pages')} json pages"
                                           if fb.get("follow_pages") else "")
                                    )
                                else:
                                    events_list.append(
                                        f"Following baseline: {len(fresh_users)} tracked"
                                        + (f" · {fb.get('follow_pages')} json pages"
                                           if fb.get("follow_pages") else "")
                                    )
                            else:
                                prev_map = {l.followed_username.lower(): l for l in active_links}
                                gone = [l for k, l in prev_map.items() if k not in fresh_users]
                                came = [u for k, u in fresh_users.items() if k not in prev_map]
                                # Instagram cut the list short: a name we cannot
                                # see is not proof that it left, so no unfollow
                                # row is written. The saved list is still replaced
                                # with exactly what the profile showed — the note
                                # below says how many names were not exposed.
                                _capped = total_fing > 0 and len(fresh_users) < total_fing
                                if _capped:
                                    gone = []
                                fire_gone = True
                                if len(gone) >= MASS_REMOVE_MIN:
                                    if _follow_suspect.get(target.id) == {k for k in prev_map if k not in fresh_users}:
                                        _follow_suspect.pop(target.id, None)
                                    else:
                                        _follow_suspect[target.id] = {k for k in prev_map if k not in fresh_users}
                                        fire_gone = False
                                else:
                                    _follow_suspect.pop(target.id, None)
                                # Name-level rows are about to exist: the count
                                # row below must not repeat the same change.
                                _fired_names = bool(came) or (fire_gone and bool(gone))
                                for u in came:
                                    db.add(Detection(
                                        account=tuname,
                                        type="Following change",
                                        detail=f"Followed · {u}",
                                        caption=f"Started following {u}.",
                                        link=_profile_link(u),
                                        person=u,
                                        media_url="",
                                    ))
                                    events_list.append(f"Followed {u}")
                                if fire_gone:
                                    for l in gone:
                                        db.add(Detection(
                                            account=tuname,
                                            type="Following change",
                                            detail=f"Unfollowed · {l.followed_username}",
                                            caption=f"Unfollowed {l.followed_username}.",
                                            link=_profile_link(l.followed_username),
                                            person=l.followed_username,
                                            media_url="",
                                        ))
                                        events_list.append(f"Unfollowed {l.followed_username}")
                                # The fresh list REPLACES the old one — delete the
                                # old rows, store exactly what the profile showed.
                                # Keeping names Instagram no longer displays would
                                # make the saved list drift away from the truth.
                                db.query(FollowingLink).filter_by(target_id=target.id).delete(
                                    synchronize_session=False
                                )
                                for k, u in fresh_users.items():
                                    db.add(FollowingLink(target_id=target.id, followed_pk=k, followed_username=u))
                                if not _fired_names:
                                    # Nothing changed by name: say what the list
                                    # actually gave, so "no row" stays readable.
                                    # Front of the list: the summary keeps only
                                    # the first two notes, and this one matters.
                                    events_list.insert(
                                        0,
                                        "Following list checked · "
                                        f"{len(fresh_users)} names"
                                        + (
                                            f" ({total_fing} on profile · "
                                            f"{total_fing - len(fresh_users)} not exposed by Instagram)"
                                            if total_fing > len(fresh_users)
                                            else ""
                                        ),
                                    )
                            # Real save happened (committed just below): the
                            # Cycle page will show this once the commit lands.
                            _save_rec = (len(fresh_users), total_fing)
                            # One durable line per cycle in Settings → Logs:
                            # "how much came back" must survive the cycle reset.
                            _what = (
                                f" · {len(came)} followed"
                                + (f", {len(gone)} unfollowed" if fire_gone else "")
                                if _fired_names
                                else (" · baseline" if not active_links else " · no change")
                            )
                            db.add(AppLog(
                                tone="ok",
                                message=(
                                    f"{tuname} · following list {len(fresh_users)}/"
                                    f"{total_fing or '?'} names{_what}"
                                )[:500],
                            ))

                    target.last_check = _stamp()
                    target.last_activity = (
                        "; ".join(events_list[:2]) if events_list else f"Auto page scrape: {fb['followers']} followers"
                    )
                    # Exact page-JSON digits always win (profile truth). Rounded
                    # meta guesses only fill blanks, never clobber exact.
                    if fb.get("exact_followers", 0) > 0:
                        target.followers = str(fb["exact_followers"])
                    elif (target.followers or "—") in ("—", ""):
                        v = parse_count(fb["followers"])
                        if v >= 0:
                            target.followers = str(v)
                    if fb.get("exact_following", 0) > 0:
                        target.following = str(fb["exact_following"])
                    elif (target.following or "—") in ("—", ""):
                        v = parse_count(fb["following"])
                        if v >= 0:
                            target.following = str(v)
                    if fb.get("exact_posts", 0) > 0 and not _hold_posts:
                        target.posts = fb["exact_posts"]
                    elif fb["posts"] and not _hold_posts:
                        target.posts = fb["posts"]
                    if fb.get("bio"):
                        target.bio = fb["bio"][:500]
                    # Avatar already handled by _avatar_decision above.
                    # The count moved but no name row fired? Say it plainly: the
                    # visible list can be capped and still the count is a fact.
                    _move = _count_move_detail(
                        _prev_fing,
                        parse_count(target.following or ""),
                        _save_rec[0] if _save_rec else None,
                        len(fresh_following),
                        total_fing,
                    )
                    if _move and not _fired_names:
                        db.add(Detection(
                            account=tuname,
                            type="Following change",
                            detail=_move[:500],
                            caption=_move[:1000],
                            link="",
                            person="",
                        ))
                        target.last_activity = "; ".join(([_move] + events_list)[:2])
                    if monitor is not None:
                        monitor.last_check = _stamp()
                        if monitor.status in ("Unverified", "Expiring"):
                            monitor.status = "Live"
                    _dropped = _prune_storage(db, target)  # latest 3 posts + current following only
                    db.commit()
                    _delete_pruned_files(_dropped, db)  # disk goes only after the commit
                    if _save_rec is not None:
                        _publish_save(monitor_name, tuname, _save_rec[0], _save_rec[1])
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
        # ALWAYS return the browser context to the pool. Leaking it on an
        # error path meant the next check re-used a wedged context and hung
        # for minutes inside the first call (no API log, no error, no data).
        _rel = locals().get("release")
        if _rel is not None:
            try:
                await _rel(monitor_name)
            except Exception:
                pass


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


async def _check_feed(db, target, monitor_name: str, fresh, ctx, events: list, beat=None) -> None:
    """Stories, then posts, then following diff. Appends (event, link, media_url)."""
    from datetime import datetime as _dt
    from datetime import timezone as _tz

    from ..models import FollowingLink, MediaItem, ProfileCheck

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
    from .human import pause as _hpfeed

    await _hpfeed("feed-beat", 30.0, 60.0)
    if beat is not None:
        try:
            beat()
        except Exception:
            pass
    stories = await fetch_stories(ctx, fresh.uid)
    _set_detail(monitor_name, f"stories {len(stories)} · now scanning posts…")
    story_prev = {k: v for k, v in prev.items() if v["kind"] == "story"}
    story_baseline = db.query(ProfileCheck).filter_by(target_id=target.id).count() == 0 and not story_prev
    story_ev, story_up, story_missing, pruned = media_events(story_prev, stories, story_baseline, now_epoch)

    # Scroll down to the grid, then look at recent posts.
    await _hpfeed("grid-beat", 5.0, 10.0)
    if beat is not None:
        try:
            beat()
        except Exception:
            pass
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

    def _feed_progress(scanned: int) -> None:
        _set_detail(monitor_name, f"posts scanned {scanned}…")

    if need_feed:
        feed = await fetch_feed(ctx, fresh.uid, until_pks=anchor, progress=_feed_progress)
        _feed_skip[target.id] = 0
    else:
        feed = await fetch_feed(ctx, fresh.uid, pages=1, until_pks=anchor, progress=_feed_progress)
        _feed_skip[target.id] = skips + 1
    _set_detail(monitor_name, f"posts seen {len(feed)} · comparing…")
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
                caption=m.caption[:2000], image_url="",
            ))
        else:
            row.last_seen = _dt.now(_tz.utc)
            row.miss_count = 0
            row.image_url = ""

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
        events.append((ev, link, ""))

    for pk in pruned + [pk for pk in story_missing if pk in by_pk and by_pk[pk].kind == "story"]:
        row = by_pk.get(pk)
        if row is not None and row.kind == "story":
            db.delete(row)

    # Following: 95% rule. The profile count only decides WHETHER to scroll; a
    # scrolled list is stored when it reaches 95% of that count (Instagram caps
    # big lists, so 100% is impossible). Anything shorter stores nothing and
    # alleges nothing — it cools down and retries next cycle. When the fetch is
    # short of the count, removals are not alleged: an unseen name has not left.
    last_links = db.query(FollowingLink).filter_by(target_id=target.id).all()
    tid = target.id
    active = [l for l in last_links if not l.removed]
    cooled = _follow_cooldown_until.get(tid, 0.0) > time.time()
    expected = max(0, fresh.following)
    # Re-fetch only when the stored list is NOT close to the page count.
    # A 1970-of-2010 list is complete for our purposes (Instagram hides the
    # rest); exact equality would re-fetch 40+ API pages EVERY cycle.
    if (
        active
        and not _baseline_acceptable(len(active), expected)
        and not cooled
    ):
        _set_phase(monitor_name, "following")
        _park(db)  # following scroll can take minutes: free the connection
        live = await fetch_following(ctx, fresh.uid, _progress_beat(beat, monitor_name, target.username, expected))
        _park(db)
        if not _baseline_acceptable(len(live), expected):
            # Incomplete scroll: any diff would be fiction. Save nothing,
            # fire nothing, try again later. Reason recorded for the admin.
            _follow_cooldown_until[tid] = time.time() + 3600
            _follow_suspect.pop(tid, None)
            target.last_activity = (
                f"Following list incomplete ({len(live)}/{expected or '?'}), retry next cycle"
            )
        else:
            if len(live) < expected:
                # Stored despite a small shortfall: Instagram hides a sliver
                # of large lists — record it, never invent it.
                target.last_activity = (
                    f"Following refresh stored {len(live)}/{expected} "
                    f"(IG hides the rest)"
                )
            prev_users = {l.followed_username.lower(): l.followed_username for l in active}
            fevs = following_events(prev_users, live, had_baseline=True)
            if len(live) < expected:
                # Capped list: an unseen name is not an unfollow. Keep every
                # stored name and allege nothing (the note above says how many
                # Instagram did not show).
                fevs = [e for e in fevs if not e.detail.startswith("Unfollowed")]
                _follow_suspect.pop(tid, None)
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
            for ev in fevs:
                # Link-only history: a followed/unfollowed person's DP is not
                # stored or fetched; the profile URL is the useful record.
                events.append((ev, _profile_link(ev.person), ""))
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
            # The fresh list REPLACES the old one (same rule as the page path):
            # delete the old rows, store exactly what was fetched.
            db.query(FollowingLink).filter_by(target_id=target.id).delete(
                synchronize_session=False
            )
            for uname, f in live_by_user.items():
                db.add(FollowingLink(
                    target_id=target.id, followed_pk=f.pk if f.pk.isdigit() else uname,
                    followed_username=f.username, pic_url="",
                ))
    elif not last_links:
        # No baseline yet: fetch, but store it ONLY if complete. Otherwise
        # cool down and retry — a partial first list must never become truth.
        _set_phase(monitor_name, "following")
        _park(db)
        live = await fetch_following(ctx, fresh.uid, _progress_beat(beat, monitor_name, target.username, expected))
        _park(db)
        if _baseline_acceptable(len(live), expected):
            # First list is baseline: record, never alert. A small shortfall
            # (IG hides a few entries) is stored and noted, never faked.
            if len(live) < expected:
                target.last_activity = (
                    f"Following baseline stored {len(live)}/{expected} "
                    f"(IG hides the rest)"
                )
            for f in live:  # first complete list is baseline: record, never alert
                if not valid_handle(f.username):
                    continue
                db.add(FollowingLink(
                    target_id=target.id, followed_pk=f.pk if f.pk.isdigit() else f.username.lower(),
                    followed_username=f.username, pic_url="",
                ))
        else:
            _follow_cooldown_until[tid] = time.time() + 3600
