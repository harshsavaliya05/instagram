"""Step-4 media store. Downloads post/reel cover photos via the same
logged-in session and saves them under backend/media/.

Safety rules:
- Filename comes ONLY from the validated media pk (alnum + underscore).
  Extension comes from the response Content-Type allowlist, never from URL.
- 5 MB per file, 2 GB directory cap: beyond that we keep URLs only.
- Non-image / oversize / failed downloads are skipped silently (URL kept).
- Nothing here ever executes or serves files; Phase 3 serves via authed API.
"""

from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path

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
EXT_BY_TYPE = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}
WEBP_QUALITY = 80  # visually same, ~30% smaller than JPEG


def to_webp(data: bytes) -> bytes | None:
    """Convert JPEG/PNG bytes to WebP. Returns None when not convertible."""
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
        return out if 0 < len(out) < len(data) else None
    except Exception:
        return None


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


async def save_image(req: APIRequestContext, source_url: str, media_pk: str) -> str:
    """Returns relative filename (e.g. '123_456.jpg') or '' when skipped."""
    if not source_url.startswith("https://") or not SAFE_PK.match(media_pk or ""):
        return ""
    if dir_size() >= MAX_DIR_BYTES:
        return ""
    try:
        resp = await req.get(source_url, timeout=20000)
        if resp.status != 200:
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
