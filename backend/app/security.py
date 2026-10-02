import datetime as dt
import time
from collections import defaultdict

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


def make_token(username: str, role: str) -> str:
    exp = dt.datetime.now(dt.timezone.utc) + dt.timedelta(
        minutes=settings.JWT_EXPIRE_MINUTES
    )
    return jwt.encode(
        {"sub": username, "role": role, "exp": exp}, settings.JWT_SECRET, algorithm=ALGO
    )


def read_token(token: str) -> dict | None:
    try:
        return jwt.decode(token, settings.JWT_SECRET, algorithms=[ALGO])
    except jwt.PyJWTError:
        return None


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
