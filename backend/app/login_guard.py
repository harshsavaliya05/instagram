"""Persistent, cross-worker login lockout.

The previous counters lived in a Python dict: restarting the backend (or
running more than one worker) reset the 3-attempt timer. These helpers keep the
state in Postgres. A transaction with ``SELECT ... FOR UPDATE`` serialises
concurrent failures for the same username, so two workers cannot both grant
a fourth attempt.
"""

from __future__ import annotations

import datetime as dt
import math

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import models

LOGIN_MAX_FAILURES = 3
LOGIN_LOCK_SEC = 60
# Ignore abandoned counters after this long, so a typo months ago does not
# count towards today's lock.
STALE_AFTER = dt.timedelta(minutes=10)
# IP layer is intentionally much looser than the username layer: shared
# offices/NAT must not be locked by one person's 3 typos.
IP_MAX_FAILURES = 25
IP_WINDOW = dt.timedelta(minutes=15)
IP_LOCK_SEC = 15 * 60
IP_ESCALATE_WINDOW = dt.timedelta(hours=24)
IP_LOCKOUTS_BEFORE_BLOCK = 3
IP_BLOCK_SEC = 24 * 60 * 60


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _aware(value: dt.datetime | None) -> dt.datetime | None:
    """SQLite returns naive datetimes; Postgres returns aware ones."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=dt.timezone.utc)
    return value


def _ensure_rows(db: Session, keys: tuple[str, ...]) -> None:
    """Create missing counter rows without losing the caller's transaction.

    A concurrent worker can insert the same primary key between our read and
    write. ``begin_nested`` turns that race into a savepoint rollback, not a
    poisoned session.
    """
    existing = {
        row[0]
        for row in db.query(models.LoginAttempt.key)
        .filter(models.LoginAttempt.key.in_(keys))
        .all()
    }
    now = _now()
    for key in keys:
        if key in existing:
            continue
        try:
            with db.begin_nested():
                db.add(
                    models.LoginAttempt(
                        key=key,
                        fail_count=0,
                        locked_until=None,
                        last_failure=now,
                    )
                )
                db.flush()
        except IntegrityError:
            # Another worker created it first. The following SELECT sees it.
            pass


def login_start(db: Session, keys: tuple[str, ...]) -> tuple[int, int]:
    """Atomically reserve one password check for a username.

    Without this reservation, 20 concurrent requests all read "not locked",
    all run bcrypt, and only afterwards increment the counter — that was a
    real 3-attempt bypass. The row lock makes the check+reserve atomic across
    devices and workers. Returns ``(wait_seconds, attempts_left)``.
    """
    now = _now()
    _ensure_rows(db, keys)
    rows = (
        db.query(models.LoginAttempt)
        .filter(models.LoginAttempt.key.in_(keys))
        .with_for_update()
        .all()
    )

    # A finished lock or an abandoned old attempt starts a fresh cycle.
    for row in rows:
        last = _aware(row.last_failure)
        until = _aware(row.locked_until)
        if until and until <= now:
            row.fail_count = 0
            row.locked_until = None
        elif not until and last and now - last >= STALE_AFTER:
            row.fail_count = 0

    wait = 0
    for row in rows:
        until = _aware(row.locked_until)
        if until and until > now:
            wait = max(wait, int(math.ceil((until - now).total_seconds())))

    # Three already reserved/in-flight checks are enough for this window.
    # If the 3rd was correct, login_succeeded clears the row; if it was wrong,
    # login_failed sets the normal 60-second lock.
    if not wait and any(int(row.fail_count or 0) >= LOGIN_MAX_FAILURES for row in rows):
        for row in rows:
            row.locked_until = now + dt.timedelta(seconds=LOGIN_LOCK_SEC)
        wait = LOGIN_LOCK_SEC

    if wait:
        db.commit()
        return wait, 0

    for row in rows:
        row.fail_count = int(row.fail_count or 0) + 1
        row.last_failure = now
    db.commit()
    left = max(0, LOGIN_MAX_FAILURES - max(int(r.fail_count or 0) for r in rows))
    return 0, left


def login_cancel(db: Session, keys: tuple[str, ...]) -> None:
    """Release one reservation without recording a password failure.

    The login endpoint uses this for the first step of the optional security-key
    flow: the password was correct, but the request intentionally returns before
    issuing a token. Releasing the reservation prevents the second request from
    consuming two attempts (and locking after a correct password).
    """
    rows = (
        db.query(models.LoginAttempt)
        .filter(models.LoginAttempt.key.in_(keys))
        .with_for_update()
        .all()
    )
    for row in rows:
        count = int(row.fail_count or 0)
        if count > 0:
            row.fail_count = count - 1
    db.commit()


def login_failed(db: Session, keys: tuple[str, ...]) -> tuple[int, int]:
    """Finish a reserved attempt that turned out to be wrong.

    ``login_start`` already incremented the counter, so this must not increment
    again. It only applies the 60-second lock at the third failure. Returns
    ``(lock_seconds, attempts_left)``.
    """
    now = _now()
    _ensure_rows(db, keys)
    rows = (
        db.query(models.LoginAttempt)
        .filter(models.LoginAttempt.key.in_(keys))
        .with_for_update()
        .all()
    )

    counts: list[int] = []
    wait = 0
    for row in rows:
        until = _aware(row.locked_until)
        if until and until <= now:
            row.fail_count = 0
            row.locked_until = None
        count = int(row.fail_count or 0)
        # Direct callers (tests/other code) get a normal failure increment.
        if count == 0:
            count = 1
            row.last_failure = now
        if count >= LOGIN_MAX_FAILURES:
            row.locked_until = now + dt.timedelta(seconds=LOGIN_LOCK_SEC)
            wait = LOGIN_LOCK_SEC
        row.fail_count = count
        counts.append(count)

    # No DELETE here: the production app role deliberately lacks DELETE on
    # this table. Rows are bounded by one-per-username and stale counters are
    # reset by login_start(), so housekeeping does not need a delete either.
    db.commit()
    left = max(0, LOGIN_MAX_FAILURES - max(counts)) if counts else LOGIN_MAX_FAILURES
    return wait, left


def login_succeeded(db: Session, keys: tuple[str, ...]) -> None:
    """Clear the username counter after a valid login.

    Reset in place rather than DELETE: the Docker app role has no DELETE
    privilege on login_attempts (a compromised API cannot wipe lock rows).
    """
    db.query(models.LoginAttempt).filter(
        models.LoginAttempt.key.in_(keys)
    ).update(
        {
            models.LoginAttempt.fail_count: 0,
            models.LoginAttempt.locked_until: None,
            models.LoginAttempt.last_failure: _now(),
        },
        synchronize_session=False,
    )
    db.commit()


def _ensure_ip_row(db: Session, ip: str) -> None:
    if db.get(models.IpAttempt, ip) is not None:
        return
    try:
        with db.begin_nested():
            now = _now()
            db.add(
                models.IpAttempt(
                    ip=ip, fail_count=0, window_start=now, last_failure=now
                )
            )
            db.flush()
    except IntegrityError:
        pass


def ip_login_status(db: Session, ip: str) -> tuple[int, bool]:
    """Return ``(wait_seconds, long_block)`` for one source IP.

    ``long_block`` is the 24-hour bot block; the caller should return 403.
    A short 15-minute brute-force lock returns 429 with a countdown.
    """
    now = _now()
    row = db.get(models.IpAttempt, ip)
    if row is None:
        return 0, False
    blocked = _aware(row.blocked_until)
    if blocked and blocked > now:
        return int(math.ceil((blocked - now).total_seconds())), True
    locked = _aware(row.locked_until)
    if locked and locked > now:
        return int(math.ceil((locked - now).total_seconds())), False
    return 0, False


def ip_failed(db: Session, ip: str) -> tuple[int, bool]:
    """Record one failed login for an IP.

    Returns ``(wait_seconds, long_block)``. After 25 failures in 15 minutes
    the IP is locked for 15 minutes. Three such lockouts in 24 hours escalate
    to a 24-hour network block. Successful logins do not erase IP abuse state:
    one valid account must not reset an attacker's spray counter.
    """
    now = _now()
    _ensure_ip_row(db, ip)
    row = (
        db.query(models.IpAttempt)
        .filter(models.IpAttempt.ip == ip)
        .with_for_update()
        .one()
    )

    blocked = _aware(row.blocked_until)
    if blocked and blocked > now:
        db.commit()
        return int(math.ceil((blocked - now).total_seconds())), True

    locked = _aware(row.locked_until)
    if locked and locked > now:
        db.commit()
        return int(math.ceil((locked - now).total_seconds())), False

    # A finished lock, a new day, or an old window starts a fresh count.
    window_start = _aware(row.window_start)
    if (
        locked
        or not window_start
        or now - window_start >= IP_WINDOW
        or now - _aware(row.last_failure) >= IP_WINDOW
    ):
        row.fail_count = 0
        row.window_start = now
        row.locked_until = None

    row.fail_count = int(row.fail_count or 0) + 1
    row.last_failure = now

    if row.fail_count >= IP_MAX_FAILURES:
        row.fail_count = 0
        row.window_start = now
        row.locked_until = now + dt.timedelta(seconds=IP_LOCK_SEC)

        lock_window_start = _aware(row.lock_window_start)
        if not lock_window_start or now - lock_window_start >= IP_ESCALATE_WINDOW:
            row.lock_count = 0
            row.lock_window_start = now
        row.lock_count = int(row.lock_count or 0) + 1
        if row.lock_count >= IP_LOCKOUTS_BEFORE_BLOCK:
            row.blocked_until = now + dt.timedelta(seconds=IP_BLOCK_SEC)

    # Same as login_attempts: no DELETE privilege for the API role. A row per
    # source network is bounded and stale windows are reset in place.
    db.commit()

    blocked = _aware(row.blocked_until)
    if blocked and blocked > now:
        return int(math.ceil((blocked - now).total_seconds())), True
    locked = _aware(row.locked_until)
    if locked and locked > now:
        return int(math.ceil((locked - now).total_seconds())), False
    return 0, False
