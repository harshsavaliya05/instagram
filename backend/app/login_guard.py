"""Persistent, cross-worker login lockout.

The previous counters lived in a Python dict: restarting the backend (or
running more than one worker) reset the 3-attempt timer. These helpers keep the
state in Postgres. A transaction with ``SELECT ... FOR UPDATE`` serialises
concurrent failures for the same username/IP, so two workers cannot both grant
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
# Keep the table from growing forever. Applied only when a row is touched.
RETAIN_AFTER = dt.timedelta(days=30)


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


def login_wait_seconds(db: Session, keys: tuple[str, ...]) -> int:
    """Return the remaining lock in whole seconds, or 0 if not locked."""
    now = _now()
    rows = (
        db.query(models.LoginAttempt)
        .filter(models.LoginAttempt.key.in_(keys))
        .all()
    )
    wait = 0
    for row in rows:
        until = _aware(row.locked_until)
        if until and until > now:
            wait = max(wait, int(math.ceil((until - now).total_seconds())))
    return wait


def login_failed(db: Session, keys: tuple[str, ...]) -> tuple[int, int]:
    """Record one wrong try atomically.

    Returns ``(lock_seconds, attempts_left)``. The username key is global, so
    another device/browser sees the same lock even from a different IP.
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
        last = _aware(row.last_failure)
        until = _aware(row.locked_until)
        # A finished lock or an old typo starts a fresh 3-attempt cycle.
        if (until and until <= now) or (not until and last and now - last >= STALE_AFTER):
            row.fail_count = 0
            row.locked_until = None

        row.fail_count = int(row.fail_count or 0) + 1
        row.last_failure = now
        if row.fail_count >= LOGIN_MAX_FAILURES:
            row.locked_until = now + dt.timedelta(seconds=LOGIN_LOCK_SEC)
        counts.append(row.fail_count)

    for row in rows:
        until = _aware(row.locked_until)
        if until and until > now:
            wait = max(wait, int(math.ceil((until - now).total_seconds())))

    # Opportunistic housekeeping on a touched transaction; one DELETE with an
    # indexed predicate is cheap and keeps the table bounded.
    db.query(models.LoginAttempt).filter(
        models.LoginAttempt.last_failure < now - RETAIN_AFTER
    ).delete(synchronize_session=False)

    db.commit()
    left = max(0, LOGIN_MAX_FAILURES - max(counts)) if counts else LOGIN_MAX_FAILURES
    return wait, left


def login_succeeded(db: Session, keys: tuple[str, ...]) -> None:
    """Clear both counters after a valid login."""
    db.query(models.LoginAttempt).filter(
        models.LoginAttempt.key.in_(keys)
    ).delete(synchronize_session=False)
    db.commit()
