"""Remove all saved media except profile avatars.

Activity is now link-only: post, reel and story covers are never downloaded or
displayed. This one-off cleanup clears old cover references from the DB and
deletes the files, while keeping every ``avatar_*`` file (target profile
pictures) and all avatar paths in detections / targets / profile checks.

Usage (from /home/harsh/insta-crm/backend):
    .venv/bin/python cleanup_non_avatar_media.py            # dry run
    .venv/bin/python cleanup_non_avatar_media.py --apply    # really delete
"""
import sys

from app.db import SessionLocal
from app.models import Detection, FollowingLink, MediaItem
from app.scraper.media_store import MEDIA_DIR

apply = "--apply" in sys.argv

db = SessionLocal()
try:
    det_q = (
        db.query(Detection)
        .filter(Detection.media_url != "")
        .filter(~Detection.media_url.contains("avatar_"))
    )
    det_count = det_q.count()
    item_count = (
        db.query(MediaItem)
        .filter((MediaItem.local_path != "") | (MediaItem.image_url != ""))
        .count()
    )
    follow_count = (
        db.query(FollowingLink).filter(FollowingLink.pic_url != "").count()
    )

    files = sorted(f for f in MEDIA_DIR.iterdir() if f.is_file()) if MEDIA_DIR.exists() else []
    doomed = [f for f in files if not f.name.startswith("avatar_")]
    kept = [f for f in files if f.name.startswith("avatar_")]
    freed = sum(f.stat().st_size for f in doomed)

    print(f"DB: detections.media_url to clear: {det_count}")
    print(f"DB: media_items image/local paths to clear: {item_count}")
    print(f"DB: following_links.pic_url to clear: {follow_count}")
    print(
        f"disk: delete {len(doomed)} file(s), keep {len(kept)} avatar file(s), "
        f"free {freed / 1048576:.2f} MB"
    )
    for f in doomed[:40]:
        print("   delete:", f.name)
    if len(doomed) > 40:
        print(f"   ... and {len(doomed) - 40} more")

    if not apply:
        print("\ndry run — nothing changed. Re-run with --apply to remove them.")
    else:
        det_q.update({Detection.media_url: ""}, synchronize_session=False)
        db.query(MediaItem).filter(
            (MediaItem.local_path != "") | (MediaItem.image_url != "")
        ).update(
            {MediaItem.local_path: "", MediaItem.image_url: ""},
            synchronize_session=False,
        )
        db.query(FollowingLink).filter(FollowingLink.pic_url != "").update(
            {FollowingLink.pic_url: ""}, synchronize_session=False
        )
        db.commit()

        removed = 0
        for f in doomed:
            try:
                f.unlink()
                removed += 1
            except FileNotFoundError:
                pass
        left = list(MEDIA_DIR.iterdir()) if MEDIA_DIR.exists() else []
        total = sum(f.stat().st_size for f in left if f.is_file())
        print(f"\ndeleted {removed} file(s); media left: {len(left)} file(s), "
              f"{total / 1048576:.2f} MB")
finally:
    db.close()
