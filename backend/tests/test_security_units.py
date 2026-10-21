"""Fast, dependency-free security unit tests.

Run from backend/:  .venv/bin/python -m pytest tests/test_security_units.py
or without pytest: .venv/bin/python tests/test_security_units.py
"""

import datetime as dt
import time

from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import models
from app.config import Settings, settings
from app.login_guard import (
    ip_failed,
    ip_login_status,
    login_cancel,
    login_failed,
    login_start,
    login_succeeded,
)
from app.routers.data import _date, _like
from app.schemas import (
    MonitorCreate,
    ScheduleIn,
    clean_username,
    validate_password_strength,
)
from app.scraper.media_store import is_safe_remote_url
from app.security import (
    ip_key,
    login_security_key_ok,
    login_security_key_required,
    make_token,
    media_signature,
    rate_ok,
    read_token,
    signed_media_url,
    verify_media_signature,
)


def test_media_signature_roundtrip_and_tamper():
    signed = signed_media_url("/media/abc.webp")
    assert "?e=" in signed and "&s=" in signed
    name = "abc.webp"
    exp = str(int(time.time()) + 60)
    sig = media_signature(name, int(exp))
    assert verify_media_signature(name, exp, sig)
    assert not verify_media_signature(name, exp, sig[:-1] + ("0" if sig[-1] != "0" else "1"))
    assert not verify_media_signature(name, str(int(time.time()) - 1), sig)
    assert signed_media_url("https://cdn.example/x.jpg") == "https://cdn.example/x.jpg"
    assert signed_media_url("/other/x.jpg") == "/other/x.jpg"


def test_token_has_version_and_validates():
    token = make_token("harsh", "super_admin", 3)
    payload = read_token(token)
    assert payload and payload["sub"] == "harsh" and payload["ver"] == 3
    assert read_token(token + "x") is None


def test_rate_limiter_blocks_after_limit():
    key = f"unit-{time.time()}"
    assert all(rate_ok(key, 3) for _ in range(3))
    assert not rate_ok(key, 3)


def test_ip_key_blocks_ipv6_address_rotation():
    assert ip_key("203.0.113.5") == "203.0.113.5"
    assert ip_key("::ffff:203.0.113.5") == "203.0.113.5"
    assert ip_key("2001:db8:1:2::1") == ip_key("2001:db8:1:2:ffff::9")
    assert ip_key("2001:db8:1:3::1") != ip_key("2001:db8:1:2::1")


def test_ssrf_guard_blocks_internal_targets():
    assert not is_safe_remote_url("http://instagram.com/x.jpg")
    assert not is_safe_remote_url("https://127.0.0.1/x.jpg")
    assert not is_safe_remote_url("https://localhost/x.jpg")
    assert not is_safe_remote_url("https://169.254.169.254/latest/meta-data/")
    assert not is_safe_remote_url("https://evil.example/x.jpg")
    assert not is_safe_remote_url("https://cdninstagram.com.evil.example/x.jpg")


def test_login_security_key_is_optional_and_constant_time_checked():
    original = settings.LOGIN_SECURITY_KEY
    try:
        settings.LOGIN_SECURITY_KEY = ""
        assert not login_security_key_required()
        assert login_security_key_ok(None)
        assert login_security_key_ok("")

        settings.LOGIN_SECURITY_KEY = "test-key"
        assert login_security_key_required()
        assert login_security_key_ok("test-key")
        assert not login_security_key_ok(None)
        assert not login_security_key_ok("")
        assert not login_security_key_ok("TEST-KEY")
        assert not login_security_key_ok("test-key ")
        assert not login_security_key_ok("pässword")
    finally:
        settings.LOGIN_SECURITY_KEY = original


def test_login_cancel_releases_only_the_reservation():
    engine = create_engine("sqlite:///:memory:")
    models.LoginAttempt.__table__.create(engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    keys = (f"login-user:cancel-{time.time()}",)
    try:
        assert login_start(db, keys) == (0, 2)
        login_cancel(db, keys)
        assert login_start(db, keys) == (0, 2)
        assert login_start(db, keys) == (0, 1)
        assert login_start(db, keys) == (0, 0)
        # Once the third reservation exists, the key step must not grant a
        # fourth check.
        assert login_start(db, keys)[0] > 0
    finally:
        db.close()
        engine.dispose()


def test_username_validation():
    assert clean_username("  Some User ") == "some_user"
    for bad in ("bad/name", "x" * 65, "semi;colon", ""):
        try:
            clean_username(bad)
        except (ValueError, ValidationError):
            pass
        else:
            raise AssertionError(f"accepted invalid username {bad!r}")


def test_schedule_validation():
    ScheduleIn(day_interval=30, night_interval=45, gap_min=3, gap_max=5,
               fixed_times="10:00, 14:30", day_start="07:00", night_start="23:00")
    for kwargs in (
        {"gap_min": 5, "gap_max": 3},
        {"fixed_times": "25:00"},
        {"fixed_times": "10:00, nope"},
        {"day_start": "7:00"},
    ):
        base = dict(day_interval=30, night_interval=45, gap_min=0, gap_max=0,
                    fixed_times="", day_start="07:00", night_start="23:00")
        base.update(kwargs)
        try:
            ScheduleIn(**base)
        except ValidationError:
            pass
        else:
            raise AssertionError(f"accepted invalid schedule {kwargs}")


def test_monitor_name_validation():
    MonitorCreate(name="Monitor 01", login_user="u", login_pass="p")
    for bad in ("../etc/passwd", "bad/slash", "x" * 65):
        try:
            MonitorCreate(name=bad, login_user="u", login_pass="p")
        except ValidationError:
            pass
        else:
            raise AssertionError(f"accepted invalid monitor name {bad!r}")


def test_password_strength_policy():
    assert validate_password_strength("Strong1!") == "Strong1!"
    for bad in ("short1!", "alllower1!", "NoNumber!", "NoSpecial1", "Abcdefg1 "):
        try:
            validate_password_strength(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted weak password {bad!r}")


def test_login_lock_persists_across_worker_and_device():
    """SQLite exercises the same transaction code as Postgres.

    A brand-new Session represents a restarted process / second worker: the
    username lock must still be there.
    """
    engine = create_engine("sqlite:///:memory:")
    models.LoginAttempt.__table__.create(engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    keys = (f"login-user:unit-{time.time()}",)
    try:
        assert login_start(db, keys) == (0, 2)
        assert login_failed(db, keys) == (0, 2)
        assert login_start(db, keys) == (0, 1)
        assert login_failed(db, keys) == (0, 1)
        assert login_start(db, keys) == (0, 0)
        wait, left = login_failed(db, keys)
        assert wait > 0 and left == 0

        # Fourth concurrent request is refused before bcrypt runs.
        assert login_start(db, keys)[0] > 0

        db.close()
        db = Session()  # simulated restart / another app worker
        assert login_start(db, keys)[0] > 0

        login_succeeded(db, keys)
        assert login_start(db, keys) == (0, 2)

        # Three in-flight reservations are allowed; the fourth is blocked.
        login_succeeded(db, keys)
        assert login_start(db, keys)[0] == 0
        assert login_start(db, keys)[0] == 0
        assert login_start(db, keys)[0] == 0
        assert login_start(db, keys)[0] > 0
        login_succeeded(db, keys)
    finally:
        db.close()
        engine.dispose()


def test_ip_locks_after_25_failures_then_blocks_after_three_lockouts():
    engine = create_engine("sqlite:///:memory:")
    models.IpAttempt.__table__.create(engine)
    Session = sessionmaker(bind=engine)
    db = Session()
    ip = "203.0.113.77"
    try:
        for _ in range(24):
            wait, blocked = ip_failed(db, ip)
            assert (wait, blocked) == (0, False)
        wait, blocked = ip_failed(db, ip)
        assert wait >= 15 * 60 - 2 and not blocked
        assert ip_login_status(db, ip)[0] > 0

        # Expire the 15-minute lock twice to reach three lockouts.
        for _ in range(2):
            row = db.get(models.IpAttempt, ip)
            row.locked_until = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=1)
            row.window_start = row.locked_until
            db.commit()
            for i in range(25):
                wait, blocked = ip_failed(db, ip)
                if i < 24:
                    assert (wait, blocked) == (0, False)

        wait, blocked = ip_login_status(db, ip)
        assert blocked and wait > 23 * 60 * 60
    finally:
        db.close()
        engine.dispose()


def test_query_helpers():
    assert _like("50%_off\\") == "50\\%\\_off\\\\"
    assert _date("2026-10-21", "date_from").date().isoformat() == "2026-10-21"


def test_production_wildcard_cors_fails_closed():
    s = Settings(APP_ENV="production", CORS_ORIGINS="*")
    try:
        s.cors_list
    except RuntimeError:
        pass
    else:
        raise AssertionError("wildcard CORS accepted in production")


def test_production_requires_strong_secret_and_hosts():
    weak = Settings(APP_ENV="production", JWT_SECRET="short", ALLOWED_HOSTS="crm.example")
    try:
        weak.validate_production()
    except RuntimeError:
        pass
    else:
        raise AssertionError("weak production JWT_SECRET accepted")

    no_hosts = Settings(
        APP_ENV="production",
        JWT_SECRET="x" * 48,
        ALLOWED_HOSTS="",
        CORS_ORIGINS="https://crm.example",
    )
    try:
        no_hosts.validate_production()
    except RuntimeError:
        pass
    else:
        raise AssertionError("empty ALLOWED_HOSTS accepted in production")


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS  {name}")
            except Exception as exc:
                failures += 1
                print(f"FAIL  {name}: {type(exc).__name__}: {exc}")
    raise SystemExit(1 if failures else 0)
