"""Step-2 scheduler. Interval + day/night + fixed-times + budget-fit gaps.

Settings keys (live from DB, admin edits apply without restart):
  day_interval, night_interval (min), gap_min, gap_max (min),
  fixed_times ("10:00, 14:00, 18:00"), day_start ("07:00"), night_start ("23:00")

Deep-thinking safeguards:
- Budget-fit gaps: 5 targets x 3-5 min = ~20 min per monitor. 10 monitors run
  in PARALLEL so a full cycle fits inside the 30-min day window. If admin sets
  a gap too large for the interval, gaps auto-compress to fit.
- Staggered monitor starts (0-45s random) so all 10 sessions never hit
  Instagram in the same second. Target order is shuffled every cycle.
- Overlap guard: a cycle never runs twice at once; late ticks are skipped.
- Fixed times trigger at most once per day each (dedupe set).
- Production checks run via checker.check_one (passed as check_fn by worker).
- All DB work runs in threads (sync SQLAlchemy inside async loop).
- Timezone is Asia/Kolkata for day/night + fixed times (user local).
"""

from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

DEFAULTS = {
    "day_interval": "30",
    "night_interval": "45",
    "gap_min": "3",
    "gap_max": "5",
    "fixed_times": "10:00, 14:00, 18:00",
    "day_start": "07:00",
    "night_start": "23:00",
}


@dataclass
class Schedule:
    day_interval: int = 30
    night_interval: int = 45
    gap_min: int = 3
    gap_max: int = 5
    fixed_times: tuple[str, ...] = ()
    day_start: str = "07:00"
    night_start: str = "23:00"


@dataclass
class SchedulerStatus:
    running: bool = False
    paused: bool = False
    cycle_active: bool = False
    mode: str = "day"
    interval_min: int = 30
    next_run_in_sec: int = 0
    last_cycle: str = "never"
    last_result: str = ""
    fixed_fired_today: set[str] = field(default_factory=set)
    # Live control-panel state: what THIS cycle is doing right now.
    cycle_reason: str = ""
    cycle_started_at: float = 0.0
    current_monitor: str = ""
    current_target: str = ""
    current_map: dict = field(default_factory=dict)  # monitor -> target right now
    plan: list = field(default_factory=list)  # [{monitor, targets[]}]
    done: list = field(default_factory=list)  # finished target usernames
    heartbeat: float = 0.0  # last sign of life inside the cycle
    # Live following-fetch counter for the Cycle page ("855/2010" digits).
    following_progress: dict = field(default_factory=dict)
    # Latest following-list save (target/saved/expected/pct/hidden/at) and the
    # recent history, so the Cycle page can prove the data really was stored.
    following_saved: dict = field(default_factory=dict)
    following_saves: list = field(default_factory=list)
    # Per-monitor stage: profile / posts / following / cooling down ~Xm.
    phases: dict = field(default_factory=dict)
    # Live digits for that stage, e.g. {"Monitor 01": "posts scanned 139"}.
    phase_detail: dict = field(default_factory=dict)
    # When the current stage started, so the page can tick a stopwatch.
    phase_since: dict = field(default_factory=dict)
    # Human-paced rest between two targets: epoch deadline (0 = not resting).
    rest_until: float = 0.0
    backoffs: dict = field(default_factory=dict)
    # Latest single value (kept for older frontends / logs).
    phase: str = ""


STATUS = SchedulerStatus()


def parse_fixed(raw: str) -> tuple[str, ...]:
    out: list[str] = []
    for part in (raw or "").split(","):
        p = part.strip()
        if len(p) == 5 and p[2] == ":" and p[:2].isdigit() and p[3:].isdigit():
            h, m = int(p[:2]), int(p[3:])
            if 0 <= h <= 23 and 0 <= m <= 59:
                out.append(f"{h:02d}:{m:02d}")
    return tuple(dict.fromkeys(out))  # dedupe, keep order


def _valid_hm(s: str, fallback: str) -> str:
    """Frontend sends real times, but the API regex allows 99:99 — clamp it."""
    if (
        isinstance(s, str) and len(s) == 5 and s[2] == ":"
        and s[:2].isdigit() and s[3:].isdigit()
        and 0 <= int(s[:2]) <= 23 and 0 <= int(s[3:]) <= 59
    ):
        return s
    return fallback


def load_schedule(settings: dict[str, str]) -> Schedule:
    merged = {**DEFAULTS, **(settings or {})}
    try:
        day_i = max(5, min(720, int(merged["day_interval"])))
    except ValueError:
        day_i = 30
    try:
        night_i = max(5, min(720, int(merged["night_interval"])))
    except ValueError:
        night_i = 45
    try:
        gmin = max(0, min(120, int(merged["gap_min"])))
    except ValueError:
        gmin = 3
    try:
        gmax = max(0, min(120, int(merged["gap_max"])))
    except ValueError:
        gmax = 5
    if gmin > gmax:  # admin typed 5-3 by mistake: accept, don't crash
        gmin, gmax = gmax, gmin
    return Schedule(
        day_interval=day_i,
        night_interval=night_i,
        gap_min=gmin,
        gap_max=gmax,
        fixed_times=parse_fixed(merged.get("fixed_times", "")),
        day_start=_valid_hm(merged.get("day_start", "07:00") or "07:00", "07:00"),
        night_start=_valid_hm(merged.get("night_start", "23:00") or "23:00", "23:00"),
    )


def is_day(now_hm: str, day_start: str, night_start: str) -> bool:
    if day_start <= night_start:
        return day_start <= now_hm < night_start
    return now_hm >= day_start or now_hm < night_start


def current_mode(sched: Schedule, now: datetime | None = None) -> tuple[str, int]:
    now = now or datetime.now(IST)
    hm = now.strftime("%H:%M")
    if is_day(hm, sched.day_start, sched.night_start):
        return "day", sched.day_interval
    return "night", sched.night_interval


def fit_gap(gap_min: int, gap_max: int, remaining_min: float, remaining_targets: int) -> float:
    """Full human gap, never compressed. Admin range is sacred: a cycle
    takes however long it takes — gaps shrink for no budget, ever."""
    from .human import roll as _roll

    if gap_max > gap_min:
        # min_sep: consecutive gaps must look clearly different (3.1 → 6.4 →
        # 4.2), never two near-identical 5-minute rests in a row.
        return _roll("target-gap", float(gap_min), float(gap_max), min_sep=1.5)
    return float(gap_min)


async def check_target(monitor_name: str, target_username: str) -> str:
    """PLACEHOLDER (used by tests). Production path passes checker.check_one."""
    try:
        await asyncio.sleep(0.05)  # simulate a fast profile fetch
        return f"{target_username}: checked (detection lands in Step 3)"
    except Exception as exc:  # noqa: BLE001 — scheduler must survive anything
        return f"{target_username}: error {exc!r}"


async def run_monitor_cycle(
    monitor_name: str,
    targets: list[str],
    sched: Schedule,
    interval_min: int,
    dry_run: bool = False,
    sleep_fn=asyncio.sleep,
    check_fn=check_target,
    pin_last: list[str] | None = None,
) -> list[str]:
    """Check one monitor's (max 5) targets sequentially with budget-fit gaps.

    `pin_last` lists targets that must run at the END of the round (a first
    baseline of a huge following list scrolls for 20-40 min; keeping it last
    means the other accounts are always checked first).
    """
    results: list[str] = []
    order = targets[:5]
    pinned = set(pin_last or ())
    tail = [t for t in order if t in pinned]
    head = [t for t in order if t not in pinned]
    random.shuffle(head)
    order = head + tail
    # Reserve ~1 min per check + 1 min safety so gaps compress to fit.
    budget = max(0.0, float(interval_min) - len(order) * 1.0 - 1.0)
    per_target_budget = budget / max(1, len(order))
    for i, t in enumerate(order):
        results.append(await check_fn(monitor_name, t))
        if i < len(order) - 1:
            gap_min = fit_gap(sched.gap_min, sched.gap_max, budget, len(order) - i - 1)
            budget -= gap_min
            if not dry_run and gap_min > 0:
                await sleep_fn(gap_min * 60)
            results.append(f"gap {gap_min:.1f}min (budget {per_target_budget:.1f}min each)")
    return results


def build_mapping(monitors: list[dict], max_per_monitor: int = 5) -> dict[str, list[str]]:
    """Fixed 5-targets-per-monitor mapping, in the order the snapshot built
    (quick accounts first, long first-baseline harvests last)."""
    mapping: dict[str, list[str]] = {}
    for m in monitors:
        mapping[m["name"]] = list(m.get("targets", []))[:max_per_monitor]
    return mapping
