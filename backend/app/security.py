import datetime as dt
import hashlib
import hmac
import math
import threading
import time
from collections import defaultdict
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import bcrypt
import jwt

from .config import settings

ALGO = "HS256"


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=12)).decode()


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), hashed.encode())
    except ValueError:
        return False


def make_token(username: str, role: str, token_version: int = 0) -> str:
    now = dt.datetime.now(dt.timezone.utc)
    exp = now + dt.timedelta(minutes=max(5, min(1440, settings.JWT_EXPIRE_MINUTES)))
    return jwt.encode(
        {
            "sub": username,
            "role": role,
            "ver": int(token_version),
            "iat": now,
            "iss": "insta-crm",
            "exp": exp,
        },
        settings.jwt_secret,
        algorithm=ALGO,
    )


def read_token(token: str) -> dict | None:
    try:
        return jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[ALGO],
            options={"require": ["exp", "sub"]},
        )
    except jwt.PyJWTError:
        return None


# A real bcrypt hash for a throwaway value. Verifying it on an unknown username
# keeps the response time close to a wrong-password attempt, so the login form
# does not reveal which usernames exist.
_DUMMY_HASH = bcrypt.hashpw(b"not-a-real-password", bcrypt.gensalt(rounds=12)).decode()


def burn_password_check(password: str) -> None:
    try:
        bcrypt.checkpw(password.encode()[:128], _DUMMY_HASH.encode())
    except Exception:
        pass


# Simple in-memory login throttle: max 10 FAILED attempts per IP per 10 min.
# _attempts used to grow forever: an IP key was created on every probe and
# never removed, so a long-running 24x7 server leaked memory one dict entry
# per unique source IP. _sweep() drops fully-expired keys.
_attempts: dict[str, list[float]] = defaultdict(list)
WINDOW_SEC = 600
MAX_ATTEMPTS = 10
SWEEP_EVERY = 100  # check for dead keys every N calls


def _sweep(now: float) -> None:
    for ip in [k for k, v in _attempts.items() if not v or now - max(v) >= WINDOW_SEC]:
        _attempts.pop(ip, None)


def throttle_ok(ip: str) -> bool:
    now = time.time()
    if len(_attempts) > MAX_ATTEMPTS * 4 and len(_attempts) % SWEEP_EVERY == 0:
        _sweep(now)
    window = [t for t in _attempts[ip] if now - t < WINDOW_SEC]
    _attempts[ip] = window
    return len(window) < MAX_ATTEMPTS


def throttle_hit(ip: str) -> None:
    _attempts[ip].append(time.time())


# Login lockout: exactly 3 wrong tries, then all logins from that IP/account are
# refused for 60 seconds. Counters reset when the timer expires, so the next
# cycle gets another 3 tries instead of locking on the first typo.
LOGIN_MAX_FAILURES = 3
LOGIN_LOCK_SEC = 60
_login_failures: dict[str, tuple[int, float, float]] = {}  # count, lock_until, last_fail
_login_lock = threading.Lock()


def _login_entry(key: str, now: float) -> tuple[int, float]:
    entry = _login_failures.get(key)
    if entry is None:
        return 0, 0.0
    count, lock_until, last_fail = entry
    if (lock_until and lock_until <= now) or (not lock_until and now - last_fail >= 600):
        _login_failures.pop(key, None)
        return 0, 0.0
    return count, lock_until


def login_wait_seconds(keys: tuple[str, ...]) -> int:
    now = time.monotonic()
    with _login_lock:
        wait = 0
        for key in keys:
            _, lock_until = _login_entry(key, now)
            if lock_until > now:
                wait = max(wait, int(math.ceil(lock_until - now)))
        return wait


def login_failed(keys: tuple[str, ...]) -> tuple[int, int]:
    """Record one wrong try. Returns (lock_seconds, attempts_left)."""
    now = time.monotonic()
    with _login_lock:
        counts = []
        for key in keys:
            count, lock_until = _login_entry(key, now)
            count += 1
            if count >= LOGIN_MAX_FAILURES:
                lock_until = now + LOGIN_LOCK_SEC
            _login_failures[key] = (count, lock_until, now)
            counts.append(count)
        if len(_login_failures) > 1000:
            for key in [k for k, (_, until, last) in _login_failures.items()
                        if (until and until <= now) or (not until and now - last >= 600)]:
                _login_failures.pop(key, None)
        wait = 0
        for key in keys:
            _, lock_until = _login_entry(key, now)
            if lock_until > now:
                wait = max(wait, int(math.ceil(lock_until - now)))
        left = max(0, LOGIN_MAX_FAILURES - max(counts))
        return wait, left


def login_succeeded(keys: tuple[str, ...]) -> None:
    with _login_lock:
        for key in keys:
            _login_failures.pop(key, None)





def client_ip(request) -> str:
    """Best-effort source address.

    X-Forwarded-For is only honoured when TRUST_PROXY is explicitly enabled:
    otherwise any client could rotate the header and bypass the login throttle.
    """
    if settings.TRUST_PROXY:
        forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        if forwarded:
            return forwarded
    return request.client.host if request.client else "unknown"


# General API limiter (per process). Sliding window, keys are swept so a
# long-running server cannot leak one entry per IP forever.
_hits: dict[str, list[float]] = defaultdict(list)
_HITS_SWEEP_EVERY = 2000


def rate_ok(key: str, limit: int, window: float = 60.0) -> bool:
    now = time.monotonic()
    window_hits = [t for t in _hits[key] if now - t < window]
    if len(_hits) > _HITS_SWEEP_EVERY:
        for k in [k for k, v in _hits.items() if not v or now - max(v) >= 300]:
            _hits.pop(k, None)
    if len(window_hits) >= limit:
        _hits[key] = window_hits
        return False
    window_hits.append(now)
    _hits[key] = window_hits
    return True


def _media_key() -> bytes:
    return hashlib.sha256(("media:" + settings.jwt_secret).encode()).digest()


def media_signature(name: str, exp: int) -> str:
    msg = f"{name}:{int(exp)}".encode()
    return hmac.new(_media_key(), msg, hashlib.sha256).hexdigest()


def signed_media_url(url: str) -> str:
    """Turn a stored /media/<file> path into a short-lived signed URL.

    Remote https URLs and anything else pass through untouched. Signing in the
    API (not the browser) means a leaked page URL expires and a bare
    /media/<file> request is rejected.
    """
    if not url:
        return url
    try:
        parts = urlsplit(url)
        if parts.scheme or parts.netloc:
            return url
        path = parts.path
        if not path.startswith("/media/"):
            return url
        name = path[len("/media/"):]
        if not name or "/" in name or "\\" in name:
            return url
        exp = int(time.time()) + max(60, settings.MEDIA_URL_TTL_SEC)
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        query.update({"e": str(exp), "s": media_signature(name, exp)})
        return urlunsplit(("", "", path, urlencode(query), ""))
    except Exception:
        return url


def verify_media_signature(name: str, exp: str, sig: str) -> bool:
    try:
        exp_i = int(exp)
    except (TypeError, ValueError):
        return False
    if exp_i < time.time():
        return False
    return hmac.compare_digest(media_signature(name, exp_i), sig or "")


def audit(db, actor: str, action: str, *, target: str = "", detail: str = "", ip: str = "") -> None:
    """Write one human-readable admin action line.

    Deliberately takes no passwords/tokens/cookies. The log is visible to every
    authenticated user, so it records WHO did WHAT to WHICH target only.
    """
    from .models import AppLog

    msg = f"{actor or 'unknown'} {action}"
    if target:
        msg += f": {target}"
    if detail:
        msg += f" ({detail})"
    if ip:
        msg += f" from {ip}"
    db.add(AppLog(tone="ok", message=msg[:1000]))
