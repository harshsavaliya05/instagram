"""Human cadence: every bot timing random, never repeating back-to-back.

One rule for the whole scraper: no fixed sleeps, no fixed click points, no
fixed scroll landings. Every helper remembers its last value per key and
re-rolls on a repeat, so consecutive movements always differ.
"""
from __future__ import annotations

import asyncio
import random

_last: dict[str, float] = {}


def roll(key: str, lo: float, hi: float, min_sep: float | None = None) -> float:
    """Random value in [lo, hi], guaranteed different from the last roll.

    The RESULT is verified against the previous value (up to 12 fresh
    attempts, then a mirrored fallback) — a single blind shift can still
    land next to the previous value, so shifting without verifying proves
    nothing. Minimum separation scales with the range, or use min_sep to
    force a visibly different number (target gaps: 3 → 6 → 4, never 5.0/5.2).
    """
    if hi <= lo:
        v = round(lo, 2)
        _last[key] = v
        return v
    base = min(max(0.05, (hi - lo) * 0.05), (hi - lo) / 2.0 or 0.05)
    thr = max(base, float(min_sep)) if min_sep else base
    thr = min(thr, (hi - lo) * 0.9 or base)
    prev = _last.get(key)
    v = round(random.uniform(lo, hi), 2)
    for _ in range(12):
        if prev is None or abs(v - prev) >= thr:
            break
        v = round(random.uniform(lo, hi), 2)
    else:
        if prev is not None:
            up = prev + thr if prev + thr <= hi else None
            dn = prev - thr if prev - thr >= lo else None
            v = round(up if up is not None else (dn if dn is not None else (lo + hi) / 2.0), 2)
    _last[key] = v
    return v


async def pause(key: str, lo: float, hi: float) -> float:
    """Sleep a rolled duration. Returns what was slept."""
    v = roll(key, lo, hi)
    await asyncio.sleep(v)
    return v


def roll_seq(key: str, lo: float, hi: float, n: int, min_sep: float | None = None) -> list[float]:
    """n rolled values, no two consecutive equal (for pre-baked JS loops)."""
    return [roll(key, lo, hi, min_sep=min_sep) for _ in range(n)]


def roll_fracs(key: str, n: int) -> list[float]:
    """Random scroll landing fractions (0.55-1.0 of scrollHeight)."""
    return roll_seq(key, 0.55, 1.0, n)


def roll_blocks(key: str, n: int) -> list[str]:
    """Random scrollIntoView blocks, never repeating back-to-back."""
    opts = ["start", "center", "end"]
    out: list[str] = []
    for _ in range(n):
        choices = [o for o in opts if not out or o != out[-1]] or opts
        out.append(random.choice(choices))
    _last[key] = float(len(out))
    return out


def roll_bools(key: str, n: int, prob: float = 0.22) -> list[bool]:
    """Random True/False flags (e.g. scroll-up-then-down re-reads)."""
    return [random.random() < prob for _ in range(n)]


async def wait_page(page, key: str, lo_ms: int, hi_ms: int) -> int:
    """page.wait_for_timeout with a rolled duration. Returns ms waited."""
    ms = int(roll(key, lo_ms / 1000.0, hi_ms / 1000.0) * 1000)
    await page.wait_for_timeout(ms)
    return ms


def type_delay(key: str, lo: float = 35.0, hi: float = 110.0) -> float:
    """Random per-keystroke delay for keyboard.type()."""
    return roll(key, lo, hi)


async def click_human(page, locator, key: str = "click") -> None:
    """Click at a random point inside the element (never center-locked)."""
    await pause(f"{key}-pre", 0.4, 1.4)
    try:
        box = await locator.bounding_box()
    except Exception:
        box = None
    if box and box.get("width", 0) > 0 and box.get("height", 0) > 0:
        x = box["x"] + random.uniform(0.2, 0.8) * box["width"]
        y = box["y"] + random.uniform(0.2, 0.8) * box["height"]
        await page.mouse.click(x, y)
    else:
        await locator.click()
