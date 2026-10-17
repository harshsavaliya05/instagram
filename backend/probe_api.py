"""Standalone API probe: does the API path actually return following data?

Run while scraping is paused (no parallel session from the same session).
Prints timing + counts for profile and following fetches on both big
accounts, and the raw API status codes via the ig_api log.
"""
import asyncio
import time

from app.scraper.ig_client import fetch_following, fetch_profile
from app.scraper.pool import acquire, release


async def probe(monitor: str, username: str) -> None:
    ctx = await acquire(monitor)
    print(f"\n=== {monitor} -> {username} ===")
    try:
        t0 = time.monotonic()
        prof = await fetch_profile(ctx, username)
        print(f"profile: {time.monotonic() - t0:5.1f}s uid={prof.uid} "
              f"following={prof.following} posts={prof.media_count} private={prof.is_private}")
        if not prof.uid:
            return
        t0 = time.monotonic()
        rows = await fetch_following(ctx, prof.uid)
        print(f"following: {time.monotonic() - t0:5.1f}s fetched={len(rows)} "
              f"(expected {prof.following})")
    finally:
        await release(monitor)


async def main() -> None:
    await probe("Monitor 01", "diamond.dealer")
    await probe("Monitor 02", "iamthediamondguy")


asyncio.run(main())
