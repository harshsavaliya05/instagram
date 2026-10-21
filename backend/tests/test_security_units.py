"""Fast, dependency-free security unit tests.

Run from backend/:  .venv/bin/python -m pytest tests/test_security_units.py
or without pytest: .venv/bin/python tests/test_security_units.py
"""

import time

from pydantic import ValidationError

from app.config import Settings
from app.routers.data import _date, _like
from app.schemas import (
    MonitorCreate,
    ScheduleIn,
    clean_username,
    validate_password_strength,
)
from app.scraper.media_store import is_safe_remote_url
from app.security import (
    login_failed,
    login_succeeded,
    login_wait_seconds,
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


def test_ssrf_guard_blocks_internal_targets():
    assert not is_safe_remote_url("http://instagram.com/x.jpg")
    assert not is_safe_remote_url("https://127.0.0.1/x.jpg")
    assert not is_safe_remote_url("https://localhost/x.jpg")
    assert not is_safe_remote_url("https://169.254.169.254/latest/meta-data/")
    assert not is_safe_remote_url("https://evil.example/x.jpg")
    assert not is_safe_remote_url("https://cdninstagram.com.evil.example/x.jpg")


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


def test_login_locks_after_three_failures():
    keys = ("unit-ip", "unit-user")
    login_succeeded(keys)
    assert login_wait_seconds(keys) == 0
    wait, left = login_failed(keys)
    assert (wait, left) == (0, 2)
    wait, left = login_failed(keys)
    assert (wait, left) == (0, 1)
    wait, left = login_failed(keys)
    assert wait > 0 and left == 0
    assert login_wait_seconds(keys) > 0
    login_succeeded(keys)
    assert login_wait_seconds(keys) == 0


def test_username_lock_is_shared_across_ips_and_devices():
    user_key = f"login-user:unit-{time.time()}"
    for ip in ("10.0.0.1", "10.0.0.2", "10.0.0.3"):
        wait, _ = login_failed((f"login-ip:{ip}", user_key))
    # Same username from a brand-new IP/device is still locked.
    assert login_wait_seconds(("login-ip:10.0.0.99", user_key)) > 0
    login_succeeded((user_key,))
    assert login_wait_seconds((user_key,)) == 0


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
