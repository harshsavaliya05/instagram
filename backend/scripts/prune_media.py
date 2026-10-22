"""Delete media files in backend/media that no database row points at.

Why this exists: pruning keeps only the newest 3 covers per target and gives a
changed avatar a new filename. The rows were deleted but the files were not, so
the folder kept growing (69 files on disk vs 25 rows when this was written).

Usage (from /home/harsh/insta-crm/backend):
    .venv/bin/python prune_media.py            # dry run, lists what would go
    .venv/bin/python prune_media.py --apply    # actually delete

Never touches: files referenced by any row, files written in the last hour
(possibly not committed yet), and login screenshots (wl_*) younger than a day.
"""
import sys

from app.db import SessionLocal
from app.scraper.checker import _referenced_media
from app.scraper.media_store import MEDIA_DIR, sweep_orphans

apply = "--apply" in sys.argv

db = SessionLocal()
try:
    keep = _referenced_media(db)
finally:
    db.close()

files = sorted(f.name for f in MEDIA_DIR.iterdir() if f.is_file())
orphans = [n for n in files if n not in keep]
print(f"media files: {len(files)} | referenced by a row: {len(keep)}")
print(f"not referenced: {len(orphans)}")
for n in orphans[:40]:
    print("   ", n)
if len(orphans) > 40:
    print(f"    ... and {len(orphans) - 40} more")

if not apply:
    print("\ndry run — nothing deleted. Re-run with --apply to remove them.")
else:
    removed = sweep_orphans(keep, force=True)
    print(f"\ndeleted {len(removed)} file(s)")
    left = [f for f in MEDIA_DIR.iterdir() if f.is_file()]
    total = sum(f.stat().st_size for f in left)
    print(f"files left: {len(left)} | size: {total / 1048576:.2f} MB")
