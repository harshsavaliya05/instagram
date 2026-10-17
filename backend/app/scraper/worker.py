"""Scheduler worker: tick loop wired into the API lifespan (no extra process).

- Ticks every 30s, reads schedule live from DB (admin edits apply instantly).
- Interval cycles + fixed-time force runs (once per time per day).
- Parallel monitors (staggered starts), sequential targets with budget gaps.
- Writes AppLog rows + monitor last_check; never stores passwords.
"""

from __future__ import annotations

import asyncio
import random
import time
from datetime import datetime

from . import scheduler as S
from .scheduler import IST, STATUS

_tick_task: asyncio.Task | None = None
_lock_fd = None


def _single_instance() -> bool:
    """File lock so two API servers never scrape twice (ban risk).

    Returns True when this process owns the scheduler lock.
    """
    import fcntl
    from pathlib import Path

    global _lock_fd
    lock_path = Path(__file__).resolve().parent.parent.parent / ".scheduler.lock"
    _lock_fd = open(lock_path, "w")
    try:
        fcntl.flock(_lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


_last_prune = 0.0
PRUNE_EVERY_SEC = 1800  # hourly, not per-cycle (a cycle is 30 min anyway)


def _db_prune() -> None:
    """Bounded growth: logs keep latest 2000, profile history 20/target.

    Without this the DB grows forever on a 24x7 laptop. Detections and
    media snapshots are history and are never pruned here. Throttled to
    hourly: pruning costs one query per target, which is pure waste at
    30-min cycles.
    """
    global _last_prune
    now = time.time()
    if now - _last_prune < PRUNE_EVERY_SEC:
        return
    _last_prune = now
    from sqlalchemy import desc

    from ..db import SessionLocal
    from ..models import AppLog, ProfileCheck, Target

    db = SessionLocal()
    try:
        cutoff = db.query(AppLog.id).order_by(desc(AppLog.id)).offset(2000).limit(1).scalar()
        if cutoff is not None:
            db.query(AppLog).filter(AppLog.id < cutoff).delete(synchronize_session=False)
        for (tid,) in db.query(Target.id).all():
            keep = (
                db.query(ProfileCheck.id)
                .filter_by(target_id=tid)
                .order_by(desc(ProfileCheck.checked_at))
                .offset(20)
                .limit(1)
                .scalar()
            )
            if keep is not None:
                db.query(ProfileCheck).filter(
                    ProfileCheck.target_id == tid, ProfileCheck.id < keep
                ).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def _db_settings() -> dict[str, str]:
    from ..db import SessionLocal
    from ..models import Setting

    db = SessionLocal()
    try:
        return {r.key: r.value for r in db.query(Setting).all()}
    finally:
        db.close()


def _db_snapshot() -> tuple[list[dict], list[str]]:
    """Returns (monitors with targets, fixed-5 mapping check info).

    Single JOIN, not N+1: this ran once per cycle and used to issue one
    query per monitor-target link (50+ queries every 30 min).
    """
    from ..db import SessionLocal
    from ..models import Monitor, MonitorTarget, Target

    db = SessionLocal()
    try:
        from ..routers.targets import auto_assign_monitor
        all_targets = db.query(Target).all()
        for t in all_targets:
            if not db.query(MonitorTarget).filter_by(target_id=t.id).first():
                auto_assign_monitor(db, t.id)

        rows = (
            db.query(Monitor.name, Monitor.status, Target.username)
            .join(MonitorTarget, MonitorTarget.monitor_id == Monitor.id)
            .join(Target, Target.id == MonitorTarget.target_id)
            .all()
        )
        # A first-baseline harvest of a huge following list takes 20-40 min of
        # human scrolling. Such accounts go LAST in their monitor's list, so
        # the long scroll can never delay the other accounts' checks.
        from ..models import FollowingLink

        need_long: set[str] = set()
        for t in all_targets:
            if t.status in ("private", "not_found"):
                continue  # following list is never visible for these
            if db.query(FollowingLink).filter_by(target_id=t.id).first():
                continue
            digits = "".join(ch for ch in str(t.following or "") if ch.isdigit())
            if digits and int(digits) >= 300:
                need_long.add(t.username)
        by_name: dict[str, dict] = {}
        for name, status, username in rows:
            entry = by_name.setdefault(
                name, {"name": name, "status": status, "targets": []}
            )
            entry["targets"].append(username)
        for entry in by_name.values():
            entry["targets"] = sorted(
                entry["targets"], key=lambda u: (u in need_long, u)
            )
            entry["long"] = [u for u in entry["targets"] if u in need_long]
        out = sorted(by_name.values(), key=lambda e: e["name"])
        # Keep monitors that currently have no targets (the inner join drops
        # them) so the session count in /schedule/status stays truthful.
        linked = set(by_name)
        for m in db.query(Monitor).order_by(Monitor.name).all():
            if m.name not in linked:
                out.append({"name": m.name, "status": m.status, "targets": []})
        out.sort(key=lambda e: e["name"])
        return out, []
    finally:
        db.close()


def _db_log(tone: str, message: str) -> None:
    from ..db import SessionLocal
    from ..models import AppLog

    db = SessionLocal()
    try:
        db.add(AppLog(tone=tone, message=message[:500]))
        db.commit()
    finally:
        db.close()


def _db_touch_monitors(names: list[str], stamp: str) -> None:
    from ..db import SessionLocal
    from ..models import Monitor

    db = SessionLocal()
    try:
        for n in names:
            m = db.query(Monitor).filter_by(name=n).first()
            if m:
                m.last_check = stamp
        db.commit()
    finally:
        db.close()


async def run_cycle(reason: str) -> str:
    if STATUS.cycle_active:
        return "skip: previous cycle still running"
    STATUS.cycle_active = True
    try:
        from . import checker  # lazy: keeps API import light, avoids cycles
        settings = await asyncio.to_thread(_db_settings)
        sched = S.load_schedule(settings)
        monitors, _ = await asyncio.to_thread(_db_snapshot)
        live = [m for m in monitors if m["status"] in ("Live", "Unverified", "Expiring")]
        mapping = S.build_mapping(live)
        # Long first-baseline harvests (a huge following list, no baseline yet)
        # are pinned to the END of their monitor's round, so the 20-40 min of
        # human scrolling can never delay the other accounts' checks.
        long_last = {m["name"]: list(m.get("long", [])) for m in live}
        mode, interval = S.current_mode(sched)
        STATUS.cycle_reason = reason
        STATUS.cycle_started_at = time.time()
        STATUS.current_monitor = ""
        STATUS.current_target = ""
        STATUS.plan = [{"monitor": n, "targets": list(t)} for n, t in mapping.items()]
        STATUS.done = []
        STATUS.heartbeat = time.time()

        async def _stall_watch() -> None:
            """Every 30s, if a stage has been running way too long, write all
            asyncio task stacks to /tmp/stall.log. This is the honest answer
            to 'where is it stuck?' — no guessing, no sudo needed."""
            while True:
                await asyncio.sleep(30)
                now = time.time()
                hot = [
                    (m, int(now - since))
                    for m, since in (STATUS.phase_since or {}).items()
                    if since and now - since > 150
                ]
                if not hot:
                    continue
                try:
                    with open("/tmp/stall.log", "a", encoding="utf-8") as fh:
                        fh.write(f"\n== {datetime.now(IST):%H:%M:%S} STUCK {hot} ==\n")
                        for t in asyncio.all_tasks():
                            if t is asyncio.current_task():
                                continue
                            frames = t.get_stack()
                            where = " <- ".join(
                                f"{f.f_code.co_filename.split('/')[-1]}:{f.f_lineno}:{f.f_code.co_name}"
                                for f in frames[-5:]
                            )
                            fh.write(f"{t.get_name()}: {where or '(no python frame)'}\n")
                except Exception:
                    pass

        _watch_task = asyncio.create_task(_stall_watch())

        async def _gap(sec: float) -> None:
            STATUS.heartbeat = time.time()
            # Human-paced rest between two targets. Publish the deadline so
            # the Cycle page can count it down instead of looking dead.
            STATUS.rest_until = time.time() + float(sec)
            try:
                await asyncio.sleep(sec)
            finally:
                STATUS.rest_until = 0.0

        async def one(mname: str, tlist: list[str]) -> tuple[int, str]:
            from .human import pause as _hstag

            await _hstag("cycle-stagger", 0.0, 45.0)  # stagger starts
            if checker.backoff_active(mname):
                # Instagram rate-limited this session earlier: the check is
                # being skipped on purpose. Show it on the Cycle page so the
                # wait never looks like a stall.
                left = checker.backoff_seconds_left(mname)
                STATUS.phases[mname] = f"cooling down ~{max(1, left // 60)}m"
                STATUS.backoffs[mname] = left
                return 0, "backoff"

            async def _tracked(mm: str, tt: str):
                def _beat() -> None:
                    STATUS.heartbeat = time.time()

                STATUS.current_monitor = mm
                STATUS.current_target = tt
                STATUS.current_map[mm] = tt
                STATUS.rest_until = 0.0
                STATUS.heartbeat = time.time()
                try:
                    return await checker.check_one(mm, tt, _beat)
                finally:
                    STATUS.heartbeat = time.time()
                    STATUS.current_map.pop(mm, None)
                    if (STATUS.following_progress or {}).get("monitor") in ("", mm):
                        STATUS.following_progress = {}
                    STATUS.phases.pop(mm, None)
                    STATUS.phase_detail.pop(mm, None)
                    STATUS.phase_since.pop(mm, None)
                    STATUS.backoffs.pop(mm, None)
                    STATUS.phase = next(iter(STATUS.phases.values()), "")
                    if tt not in STATUS.done:
                        STATUS.done.append(tt)

            res = await S.run_monitor_cycle(
                mname, tlist, sched, interval,
                sleep_fn=_gap, check_fn=_tracked,
                pin_last=long_last.get(mname, []),
            )
            # Count real checks only: skip gap lines + skipped/backoff lines.
            n = sum(
                1 for r in res
                if ": " in r and not r.startswith("gap ")
                and "skipped" not in r and "backoff" not in r
            )
            if n:
                return n, ""
            # Nothing counted: report WHY so the admin isn't left blind.
            if any("session expired" in r for r in res):
                return 0, "session expired"
            if any("backoff" in r for r in res):
                return 0, "rate-limited"
            if any("skipped" in r for r in res):
                return 0, "skipped (no login?)"
            return 0, "no targets"

        results = await asyncio.gather(*(one(n, t) for n, t in mapping.items()))
        total = sum(c for c, _ in results)
        stamp = datetime.now(IST).strftime("%d %b %H:%M")
        STATUS.last_cycle = stamp
        checked_names = [n for (n, _), (c, _) in zip(mapping.items(), results) if c > 0]
        reasons = sorted({r for _, r in results if r})
        STATUS.last_result = f"{reason}: {len(mapping)} sessions, {total} targets"
        msg = f"Cycle finished · {len(mapping)} sessions · {total} targets ({reason})"
        if total == 0 and reasons:
            suffix = f"{', '.join(reasons)} — will retry next cycle"
            STATUS.last_result += f" ({suffix})"
            msg += f" · {suffix}"
        # Touch only monitors that actually checked something: otherwise the
        # Sessions page shows a fresh "Checked" time for zero work.
        await asyncio.to_thread(_db_touch_monitors, checked_names, stamp)
        await asyncio.to_thread(_db_log, "ok" if total else "warn", msg)
        await asyncio.to_thread(_db_prune)
        return STATUS.last_result
    except Exception as exc:  # noqa: BLE001 — worker must never die
        await asyncio.to_thread(_db_log, "warn", f"Cycle failed: {exc!r}"[:500])
        return f"error: {exc!r}"
    finally:
        try:
            _watch_task.cancel()
        except Exception:
            pass
        STATUS.cycle_active = False
        STATUS.current_monitor = ""
        STATUS.current_target = ""
        STATUS.current_map = {}
        STATUS.heartbeat = time.time()


async def _tick_loop() -> None:
    # Random rhythm, never fixed: after every cycle the next wait is rolled
    # fresh around the base interval (never the same twice). Manual clock
    # times are gone — a month-long catch-up simply takes as many cycles as
    # it needs; overlap never happens (a due tick while busy just pushes out).
    next_due = 0.0  # first boot runs promptly
    while True:
        try:
            now = datetime.now(IST)
            settings = await asyncio.to_thread(_db_settings)
            is_paused = settings.get("scraping_paused", "false").lower() == "true"
            STATUS.paused = is_paused
            if is_paused:
                STATUS.running = False
                STATUS.last_result = "Scraping paused by admin"
                # Paused or not, the rhythm readout must mirror the DB —
                # otherwise the dashboard keeps showing boot defaults (30 min).
                try:
                    paused_sched = S.load_schedule(settings)
                    paused_mode, paused_interval = S.current_mode(paused_sched, now)
                    STATUS.mode = paused_mode
                    STATUS.interval_min = paused_interval
                except Exception:
                    pass
                STATUS.next_run_in_sec = 0
                await asyncio.sleep(random.uniform(8, 14))
                continue

            sched = S.load_schedule(settings)
            mode, interval = S.current_mode(sched, now)
            STATUS.running = True
            STATUS.mode = mode
            STATUS.interval_min = interval
            from .human import roll as _roll

            time_now = time.time()
            if STATUS.cycle_active:
                next_due = time_now + _roll("cycle-push", 4 * 60, 7 * 60)
                STATUS.next_run_in_sec = int(next_due - time_now)
            elif time_now >= next_due:
                await run_cycle(f"{mode} ~{interval}min")
                span = max(5.0, float(interval) * 60.0)
                next_due = time.time() + _roll("cycle-gap", span * 0.7, span * 1.3)
                STATUS.next_run_in_sec = max(0, int(next_due - time.time()))
            else:
                STATUS.next_run_in_sec = max(0, int(next_due - time_now))
        except Exception:  # noqa: BLE001 — tick loop is immortal
            pass
        await asyncio.sleep(random.uniform(25, 40))


async def start() -> None:
    global _tick_task
    if not _single_instance():
        STATUS.running = False
        STATUS.last_result = "standby: scheduler already runs in another process"
        return
    if _tick_task is None or _tick_task.done():
        _tick_task = asyncio.create_task(_tick_loop())


async def stop() -> None:
    global _tick_task
    if _tick_task is not None:
        _tick_task.cancel()
        try:
            await _tick_task
        except asyncio.CancelledError:
            pass
        _tick_task = None
    STATUS.running = False
