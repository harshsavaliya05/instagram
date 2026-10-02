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


def profile_events(prev: dict | None, fresh: ProfileFresh, had_status: str) -> list[Event]:
    """prev is the last profile_checks row as dict (or None on first sight)."""
    if prev is None:
        return []  # baseline
    out: list[Event] = []
    if (prev.get("bio") or "") != (fresh.bio or ""):
        out.append(Event(
            type="Profile change",
            detail="Bio changed · previous bio saved for comparison",
            caption="Bio text changed. Previous bio saved for comparison.",
            old=(prev.get("bio") or "")[:1000],
            new=(fresh.bio or "")[:1000],
        ))
    if (prev.get("pic_url") or "") != (fresh.pic_url or "") and fresh.pic_url:
        out.append(Event(
            type="Profile change",
            detail="Profile photo changed",
            caption="New profile photo detected. Old photo saved for comparison.",
        ))
    return out


def status_events(old_status: str, fresh: ProfileFresh) -> list[Event]:
    """active/private transitions. not_found is handled by the caller (404 path)."""
    out: list[Event] = []
    if fresh.is_private and old_status == "active":
        out.append(Event(
            type="Username watch",
            detail="Account turned private",
            caption="Profile record. No media attached to this event.",
        ))
    elif not fresh.is_private and old_status == "private":
        out.append(Event(
            type="Username watch",
            detail="Account turned public again",
            caption="Profile record. No media attached to this event.",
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
                    detail=f"New reel · reel ID {m.pk.split('_')[0][:12]}",
                    caption=(m.caption or "")[:1000],
                ))
            elif m.kind == "story":
                events.append(Event(
                    type="New story", media_pk=m.pk, code="",
                    detail="New story frame · expires in ~24 h",
                    caption=(m.caption or "Story frame, expiring soon.")[:1000],
                ))
            else:
                events.append(Event(
                    type="New post", media_pk=m.pk, code=m.code,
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
    prev: dict[str, str],
    fresh: list[FollowFresh],
    had_baseline: bool,
) -> list[Event]:
    if not had_baseline:
        return []  # first list is baseline
    fresh_map = {f.pk: f.username for f in fresh if valid_pk(f.pk)}
    out: list[Event] = []
    for pk, uname in fresh_map.items():
        if pk not in prev and valid_handle(uname):
            out.append(Event(
                type="Following change", person=uname,
                detail=f"Followed · {uname}",
                caption=f"Started following {uname}. Rare move, flagged as important.",
            ))
    for pk, uname in prev.items():
        if pk not in fresh_map and valid_handle(uname):
            out.append(Event(
                type="Following change", person=uname,
                detail=f"Unfollowed · {uname}",
                caption=f"Removed {uname} from following list.",
            ))
    return out
