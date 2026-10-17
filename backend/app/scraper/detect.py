"""Pure ID-based detection logic. No network, no DB — fully unit-testable.

Frontend contract (Activity filters, exact strings):
  "New post" | "New reel" | "New story" | "Deleted" |
  "Username watch" | "Profile change" | "Following change"

Rules:
- First-ever snapshot of a target is BASELINE: recorded, never alerts.
- Deleted needs 2 consecutive misses (pagination flakiness guard).
- Stories expire naturally: no Deleted events for stories, prune after 26h.
- Bio detail always contains "Bio" (frontend bio-compare view keys on it).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

PK_RE = re.compile(r"^[0-9]+_[0-9]+$|^[0-9]+$")
CODE_RE = re.compile(r"^[A-Za-z0-9_-]{1,30}$")
HANDLE_RE = re.compile(r"^[a-z0-9_.]{1,64}$")

DELETE_GRACE_MISSES = 2
STORY_TTL_SEC = 26 * 3600


def is_out_of_window(row_taken_at: int, window_floor: int) -> bool:
    """A tracked post older than the oldest fetched item slid out of the
    fetched pages — it must not count as a deletion miss."""
    return bool(window_floor) and int(row_taken_at or 0) < window_floor


def valid_pk(pk: str) -> bool:
    return bool(PK_RE.match(pk or ""))


def valid_code(code: str) -> bool:
    return bool(CODE_RE.match(code or ""))


def valid_handle(h: str) -> bool:
    return bool(HANDLE_RE.match((h or "").lower()))


def format_count(n: int) -> str:
    try:
        n = int(n)
    except (TypeError, ValueError):
        return "—"
    if n < 0:
        return "—"
    if n < 1000:
        return str(n)
    if n < 1_000_000:
        v = n / 1000
        return f"{int(v)}K" if v.is_integer() else f"{v:.1f}K"
    v = n / 1_000_000
    return f"{int(v)}M" if v.is_integer() else f"{v:.1f}M"


def parse_count(s: str) -> int:
    """Reverse of format_count: '29.9K' -> 29900. Returns -1 when unparsable."""
    try:
        t = (s or "").strip().upper().replace(",", "")
        if not t or t == "—":
            return -1
        mult = 1
        if t.endswith("K"):
            mult, t = 1000, t[:-1]
        elif t.endswith("M"):
            mult, t = 1_000_000, t[:-1]
        return int(float(t) * mult)
    except (TypeError, ValueError):
        return -1


@dataclass
class ProfileFresh:
    username: str
    uid: str = ""
    bio: str = ""
    pic_url: str = ""
    followers: int = 0
    following: int = 0
    media_count: int = 0
    is_private: bool = False


@dataclass
class MediaFresh:
    pk: str
    kind: str  # post | reel | story
    code: str = ""
    caption: str = ""
    taken_at: int = 0
    image_url: str = ""


@dataclass
class FollowFresh:
    pk: str
    username: str
    pic_url: str = ""


@dataclass
class Event:
    """Ready to insert into detections (link built by caller)."""

    type: str
    detail: str
    caption: str = ""
    person: str = ""
    old: str = ""
    new: str = ""
    media_pk: str = ""
    code: str = ""
    pic_url: str = ""
    taken_at: int = 0  # real upload time for post/reel events


def extract_photo_id(url: str) -> str:
    """Extract unique asset identifier from Instagram CDN photo URL.
    Ignores CDN domain (famd1, fjga, etc.) and auth/cache query params.
    """
    if not url:
        return ""
    clean = url.split("?")[0].split("#")[0].rstrip("/")
    filename = clean.split("/")[-1]
    m = re.search(r"(\d+_\d+_\d+)", filename)
    if m:
        return m.group(1)
    m2 = re.search(r"(\d+_\d+)", filename)
    if m2:
        return m2.group(1)
    return filename


def dhash_bytes(body: bytes) -> str:
    """16-hex-char difference-hash of image bytes. '' when undecodable.

    Same photo at different sizes/re-encodes hashes (near-)identically;
    different photos land far apart. URL text is never compared.
    """
    try:
        import io

        from PIL import Image

        img = Image.open(io.BytesIO(body)).convert("L").resize((9, 8))
        px = list(img.getdata())
        bits = 0
        for y in range(8):
            for x in range(8):
                bits = (bits << 1) | (1 if px[y * 9 + x] > px[y * 9 + x + 1] else 0)
        return f"{bits:016x}"
    except Exception:
        return ""


def dhash_distance(a: str, b: str) -> int:
    """Hamming distance between two dhash hex strings. 999 when invalid."""
    try:
        if not a or not b:
            return 999
        return bin(int(a, 16) ^ int(b, 16)).count("1")
    except Exception:
        return 999


def profile_events(prev: dict | None, fresh: ProfileFresh, had_status: str) -> list[Event]:
    """prev is the last profile_checks row as dict (or None on first sight)."""
    if prev is None:
        return []  # baseline
    out: list[Event] = []
    # Bio change tracking is disabled per user request.
    # Photo-change is NOT decided here anymore: URL text lies (CDN variants,
    # og:image vs API formats, half-loaded pages all look "different").
    # The caller runs the hash-based gate (_avatar_decision) instead.
    return out


def status_events(old_status: str, fresh: ProfileFresh) -> list[Event]:
    """active/private transitions. not_found is handled by the caller (404 path)."""
    out: list[Event] = []
    if fresh.is_private and old_status == "active":
        out.append(Event(
            type="Username watch",
            detail="Account turned private",
            caption="Last known profile photo shown.",
        ))
    elif not fresh.is_private and old_status == "private":
        out.append(Event(
            type="Username watch",
            detail="Account turned public again",
            caption="Last known profile photo shown.",
        ))
    return out


def media_events(
    prev: dict[str, dict],
    fresh: list[MediaFresh],
    is_baseline: bool,
    now_epoch: int,
) -> tuple[list[Event], list[MediaFresh], list[str], list[str]]:
    """Returns (events, upserts, deleted_pks, pruned_story_pks).

    - New pk (non-baseline) -> New post / New reel / New story event.
    - Known pk missing from fetch -> handled by caller via miss counts
      (this function reports `missing` pks; caller increments).
    """
    fresh_pks = {m.pk for m in fresh if valid_pk(m.pk)}
    prev_pks = set(prev.keys())
    events: list[Event] = []
    upserts = [m for m in fresh if valid_pk(m.pk)]
    if not is_baseline:
        for m in fresh:
            if not valid_pk(m.pk) or m.pk in prev_pks:
                continue
            if m.kind == "reel":
                events.append(Event(
                    type="New reel", media_pk=m.pk, code=m.code,
                    taken_at=m.taken_at,
                    detail=f"New reel · reel ID {m.pk.split('_')[0][:12]}",
                    caption=(m.caption or "")[:1000],
                ))
            elif m.kind == "story":
                events.append(Event(
                    type="New story", media_pk=m.pk, code="",
                    taken_at=m.taken_at,
                    detail="New story frame · expires in ~24 h",
                    caption=(m.caption or "Story frame, expiring soon.")[:1000],
                ))
            else:
                events.append(Event(
                    type="New post", media_pk=m.pk, code=m.code,
                    taken_at=m.taken_at,
                    detail=f"New post · grid ID {m.pk.split('_')[0][:12]}",
                    caption=(m.caption or "")[:1000],
                ))
    missing = [pk for pk in prev_pks if pk not in fresh_pks]
    pruned = [
        pk for pk in missing
        if (prev[pk].get("kind") == "story")
        and (now_epoch - int(prev[pk].get("taken_at") or 0) > STORY_TTL_SEC)
    ]
    return events, upserts, missing, pruned


def confirm_deletions(prev: dict[str, dict], missing: list[str]) -> list[dict]:
    """Pks whose miss_count reached grace and qualify for a Deleted event."""
    out: list[dict] = []
    for pk in missing:
        row = prev.get(pk, {})
        if row.get("kind") not in ("post", "reel"):
            continue
        if row.get("deleted"):
            continue
        if int(row.get("miss_count") or 0) + 1 >= DELETE_GRACE_MISSES:
            out.append(row)
    return out


def following_events(
    prev_usernames: dict[str, str],
    fresh: list[FollowFresh],
    had_baseline: bool,
) -> list[Event]:
    """Diff by HANDLE, not by numeric pk.

    The API returns numeric pks, the page fallback only usernames. Keying by
    pk made the two paths fight: the same person looked new to one path and
    gone to the other, inventing mass unfollows. The handle is stable across
    both, so it is the only identity used here.
    prev_usernames: lower-handle -> display handle.
    """
    if not had_baseline:
        return []  # first list is baseline
    fresh_by_user: dict[str, FollowFresh] = {}
    for f in fresh:
        if valid_pk(f.pk) and valid_handle(f.username):
            fresh_by_user.setdefault(f.username.lower(), f)
    prev_set = set(prev_usernames.keys())
    out: list[Event] = []
    for uname, f in fresh_by_user.items():
        if uname not in prev_set:
            out.append(Event(
                type="Following change", person=f.username,
                detail=f"Followed · {f.username}",
                caption=f"Started following {f.username}. Rare move, flagged as important.",
                pic_url=(f.pic_url or "")[:1000],
            ))
    for uname, disp in prev_usernames.items():
        if uname not in fresh_by_user and valid_handle(disp):
            out.append(Event(
                type="Following change", person=disp,
                detail=f"Unfollowed · {disp}",
                caption=f"Removed {disp} from following list.",
            ))
    return out
