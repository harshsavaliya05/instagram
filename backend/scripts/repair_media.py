"""Re-fetch detection covers whose file is missing from backend/media.

Why this exists: 16 detection thumbnails were lost because a prune deleted
files that `detections.media_url` still points at — the "what is referenced"
list had forgotten that column (fixed in checker._referenced_media). The
Instagram CDN URLs kept in media_items have expired, so the only honest way to
get those pictures back is to ask Instagram again with a logged-in session;
the detection rows keep the permalink for exactly this.

Safe by design:
  - the database is only read
  - only files that are MISSING are ever written (nothing is overwritten)
  - if no saved session exists it says so and stops (scraping may be paused)

Usage (from /home/harsh/insta-crm/backend):
    .venv/bin/python repair_media.py           # dry run: list what is missing
    .venv/bin/python repair_media.py --apply   # fetch and save them
"""

from __future__ import annotations

import asyncio
import re
import sys
from pathlib import Path

from app.db import SessionLocal
from app.models import Detection, Monitor
from app.scraper.browser import session_file
from app.scraper.media_store import MEDIA_DIR, to_webp

APPLY = "--apply" in sys.argv
SHORTCODE = re.compile(r"/(?:p|reel|tv)/([A-Za-z0-9_-]+)")
IG_APP_ID = "936619743392459"
# Instagram's media id is the shortcode in base64 (their own alphabet), and
# /api/v1/media/<id>/info/ wants the number, not the shortcode: asking with the
# shortcode answers 400 "Invalid media_id" and every cover silently failed.
PK_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"


def shortcode_to_pk(code: str) -> str:
    n = 0
    for ch in code:
        n = n * 64 + PK_ALPHABET.index(ch)
    return str(n)
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0 Safari/537.36"
)


def missing_covers() -> list[tuple[str, str, str]]:
    """[(filename, shortcode, media_pk)] for every detection cover not on disk."""
    db = SessionLocal()
    try:
        rows = db.query(Detection.media_url, Detection.link).all()
    finally:
        db.close()

    out: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for url, link in rows:
        if not url or "/media/" not in url:
            continue  # a remote URL: not our file
        name = Path(url).name
        if name in seen or (MEDIA_DIR / name).exists():
            continue
        seen.add(name)
        m = SHORTCODE.search(link or "")
        if not m:
            continue  # no permalink saved: nothing to ask for
        code = m.group(1)
        if any(c not in PK_ALPHABET for c in code):
            continue
        out.append((name, code, shortcode_to_pk(code)))
    return out


async def fetch_cover(api, pk: str, name: str) -> bool:
    """Ask Instagram for this post's cover image and save it as `name`."""
    resp = await api.get(
        f"https://www.instagram.com/api/v1/media/{pk}/info/",
        headers={"x-ig-app-id": IG_APP_ID, "user-agent": UA},
    )
    if resp.status != 200:
        return False
    items = (await resp.json()).get("items") or []
    candidates = ((items[0].get("image_versions2") or {}).get("candidates") or []) if items else []
    if not candidates:
        return False
    img = await api.get(candidates[0]["url"])
    if img.status != 200:
        return False
    body = await img.body()
    if not body:
        return False
    webp = to_webp(body)
    # Save under the exact name the detection row points at — writing the
    # numeric id as the filename would leave the row broken again.
    (MEDIA_DIR / name).write_bytes(webp or body)
    return True


async def main() -> None:
    todo = missing_covers()
    print(f"detection covers missing on disk: {len(todo)}")
    for name, code, _pk in todo:
        print(f"   {name}  (post {code})")

    if not APPLY:
        print("\ndry run — nothing fetched. Re-run with --apply when scraping is running.")
        return

    db = SessionLocal()
    try:
        sessions = [session_file(m.name) for m in db.query(Monitor).all()]
    finally:
        db.close()
    sessions = [p for p in sessions if p.exists()]
    if not sessions:
        print("\nno saved session found — start the scraper (or log in) and re-run.")
        return
    print(f"\nusing {len(sessions)} saved session(s)")

    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        for shelf in sessions:
            try:
                ctx = await browser.new_context(storage_state=str(shelf))
            except Exception as exc:  # noqa: BLE001
                print("session unusable:", shelf.name, type(exc).__name__)
                continue
            try:
                for name, _code, pk in list(todo):
                    if (MEDIA_DIR / name).exists():
                        continue
                    try:
                        if await fetch_cover(ctx.request, pk, name):
                            print("restored:", name)
                    except Exception as exc:  # noqa: BLE001
                        print("failed:", name, type(exc).__name__)
            finally:
                await ctx.close()
            todo = missing_covers()
            if not todo:
                break
        await browser.close()

    left = missing_covers()
    print(f"\nstill missing after repair: {len(left)}")
    for name, _c, _pk in left:
        print("   ", name)


if __name__ == "__main__":
    asyncio.run(main())
