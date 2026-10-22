"""Avatar media store. Downloads profile pictures via the same logged-in
session and saves them under backend/media/. Post, reel and story covers are
link-only and are never downloaded here.

Safety rules:
- Filename comes ONLY from the validated media pk (alnum + underscore).
  Extension comes from the response Content-Type allowlist, never from URL.
- 5 MB per file, 2 GB directory cap: beyond that we keep URLs only.
- Non-image / oversize / failed downloads are skipped silently (URL kept).
- Nothing here ever executes or serves files; Phase 3 serves via authed API.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from playwright.async_api import APIRequestContext

MEDIA_DIR = Path(__file__).resolve().parent.parent.parent / "media"
MEDIA_DIR.mkdir(exist_ok=True)

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_DIR_BYTES = 2 * 1024 * 1024 * 1024

# dir_size() used to stat EVERY file in media/ on EVERY download. With a few
# thousand covers that is real disk IO per save. Cache it and refresh at most
# every SIZE_CACHE_SEC, adding known writes straight into the cached total.
SIZE_CACHE_SEC = 60.0
_size_cache: tuple[float, int] = (0.0, 0)  # (monotonic_ts, bytes)
_size_lock = asyncio.Lock()

SAFE_PK = re.compile(r"^[0-9A-Za-z_]+$")

# SSRF guard: only public HTTPS hosts owned by the platform. A compromised or
# manipulated API response must never make the server fetch localhost, the LAN
# or a cloud metadata endpoint.
ALLOWED_MEDIA_SUFFIXES = (
    "instagram.com",
    "cdninstagram.com",
    "fbcdn.net",
    "facebook.com",
)
_host_cache: dict[str, tuple[float, bool]] = {}
HOST_CACHE_SEC = 600.0


def is_safe_remote_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname:
            return False
        if parts.port not in (None, 443):
            return False
        host = parts.hostname.lower().rstrip(".")
        if not any(host == s or host.endswith("." + s) for s in ALLOWED_MEDIA_SUFFIXES):
            return False
        now = time.monotonic()
        cached = _host_cache.get(host)
        if cached and now - cached[0] < HOST_CACHE_SEC:
            return cached[1]
        try:
            infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        except OSError:
            _host_cache[host] = (now, False)
            return False
        safe = True
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if (
                ip.is_private
                or ip.is_loopback
                or ip.is_link_local
                or ip.is_reserved
                or ip.is_multicast
                or ip.is_unspecified
            ):
                safe = False
                break
        _host_cache[host] = (now, safe)
        return safe
    except Exception:
        return False
EXT_BY_TYPE = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}
WEBP_QUALITY = 80  # visually same, ~30% smaller than JPEG


def to_webp(data: bytes) -> bytes | None:
    """Convert JPEG/PNG bytes to WebP. Returns None when not convertible.

    Every downloaded cover/avatar is stored as WebP (the owner's rule), so the
    conversion no longer depends on the result being smaller — a few images can
    come out larger, which is fine; consistency and the folder staying small
    matter more.
    """
    try:
        from io import BytesIO

        from PIL import Image

        img = Image.open(BytesIO(data))
        if img.mode in ("RGBA", "LA", "PA"):
            pass  # WebP keeps alpha, no flatten needed
        elif img.mode != "RGB":
            img = img.convert("RGB")
        buf = BytesIO()
        img.save(buf, "WEBP", quality=WEBP_QUALITY, method=6)
        out = buf.getvalue()
        return out if out else None
    except Exception:
        return None


_SWEEP_EVERY_SEC = 3600.0
_WL_MAX_AGE_SEC = 86400.0  # login screenshots are transient, recreated on demand
_last_sweep = 0.0


def sweep_orphans(referenced: set[str], *, force: bool = False) -> list[str]:
    """Delete media files no database row points at any more.

    Why: pruning keeps only the newest 3 covers per target, and a changed
    avatar gets a new filename. The ROWS were being deleted but the FILES were
    not, so backend/media grew forever (69 files on disk vs 25 rows).

    Safety: never touches a file that is referenced, never touches a file
    younger than an hour (it may be written but not yet committed), and never
    deletes login screenshots (wl_*) before they are a day old — those are
    served live while a challenge is parked and are recreated on demand.

    Throttled to once an hour unless force=True. Returns the deleted names.
    """
    global _last_sweep
    now = time.monotonic()
    if not force and now - _last_sweep < _SWEEP_EVERY_SEC:
        return []
    _last_sweep = now
    removed: list[str] = []
    wall = time.time()
    try:
        files = [f for f in MEDIA_DIR.iterdir() if f.is_file()]
    except OSError:
        return removed
    for f in files:
        try:
            name = f.name
            if name in referenced:
                continue
            age = wall - f.stat().st_mtime
            if name.startswith("wl_"):
                if age < _WL_MAX_AGE_SEC:
                    continue
            elif age < 3600.0:
                continue
            f.unlink()
            removed.append(name)
        except OSError:
            continue
    return removed


def dir_size() -> int:
    """Cached directory size. Never walks the dir twice within a minute."""
    global _size_cache
    now = time.monotonic()
    stamp, total = _size_cache
    if now - stamp < SIZE_CACHE_SEC:
        return total
    walked = 0
    try:
        for f in MEDIA_DIR.iterdir():
            try:
                if f.is_file():
                    walked += f.stat().st_size
            except OSError:
                continue
    except OSError:
        walked = total  # transient FS error: keep last known, never spike
    _size_cache = (now, walked)
    return walked


def _note_write(nbytes: int) -> None:
    global _size_cache
    stamp, total = _size_cache
    _size_cache = (stamp, total + nbytes)


async def public_get(req: APIRequestContext, source_url: str, timeout: int = 20000):
    """GET with redirects followed manually, every hop re-checked by the SSRF guard."""
    current = source_url
    for _ in range(4):
        if not await asyncio.to_thread(is_safe_remote_url, current):
            return None
        resp = await req.get(current, timeout=timeout, max_redirects=0)
        if resp.status in (301, 302, 303, 307, 308):
            location = resp.headers.get("location") or ""
            if not location:
                return None
            current = urljoin(current, location)
            continue
        return resp
    return None


async def save_image(req: APIRequestContext, source_url: str, media_pk: str) -> str:
    """Returns relative filename (e.g. '123_456.jpg') or '' when skipped."""
    if not SAFE_PK.match(media_pk or ""):
        return ""
    if not await asyncio.to_thread(is_safe_remote_url, source_url):
        return ""
    if dir_size() >= MAX_DIR_BYTES:
        return ""
    try:
        resp = await public_get(req, source_url)
        if resp is None or resp.status != 200:
            return ""
        ctype = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
        ext = EXT_BY_TYPE.get(ctype)
        if not ext:
            return ""
        # Refuse giant files before they land in memory.
        try:
            if int(resp.headers.get("content-length") or 0) > MAX_FILE_BYTES:
                return ""
        except (TypeError, ValueError):
            pass
        body = await resp.body()
        if not body or len(body) > MAX_FILE_BYTES:
            return ""
        # JPEG/PNG -> WebP (~30% smaller) in a thread: encoding blocks CPU.
        # Already-WebP or tiny files stay as-is.
        if ctype in ("image/jpeg", "image/png"):
            webp = await asyncio.to_thread(to_webp, body)
            if webp is not None:
                body, ext = webp, ".webp"
        name = f"{media_pk}{ext}"
        dest = MEDIA_DIR / name
        if dest.exists():  # never re-download / overwrite blindly
            return name
        dest.write_bytes(body)
        _note_write(len(body))
        try:
            dest.chmod(0o600)
        except OSError:
            pass
        return name
    except Exception:
        return ""
