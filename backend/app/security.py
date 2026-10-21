import datetime as dt
import hashlib
import hmac
import ipaddress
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


def login_security_key_required() -> bool:
    """True when the optional post-password second secret is configured."""
    return bool(settings.LOGIN_SECURITY_KEY.strip())


def login_security_key_ok(candidate: str | None) -> bool:
    """Constant-time check of the optional shared second login secret.

    This is deliberately server-side only. It is a second shared password, not
    a hardware/authenticator MFA factor; do not call it phishing-resistant MFA.
    """
    expected = settings.LOGIN_SECURITY_KEY.strip()
    if not expected:
        return True
    if not candidate:
        return False
    # compare_digest(str, str) only accepts ASCII; env values or user input may
    # contain Unicode, so compare UTF-8 bytes instead of raising a 500.
    return hmac.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8"))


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


def ip_key(ip: str) -> str:
    """Stable per-network key for the IP brute-force limiter.

    A single IPv6 subscriber normally owns a /64, and privacy addresses rotate
    inside it. Hashing the full address would let one host bypass the IP limit
    by simply rotating its IPv6 address. IPv4 stays exact; IPv4-mapped IPv6 is
    treated as its IPv4 address.
    """
    raw = (ip or "").strip()
    try:
        addr = ipaddress.ip_address(raw)
    except ValueError:
        return raw[:64] or "unknown"
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return str(addr.ipv4_mapped)
        network = ipaddress.ip_network(f"{addr}/64", strict=False)
        return f"{network.network_address}/64"
    return str(addr)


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
