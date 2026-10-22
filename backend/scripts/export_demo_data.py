#!/usr/bin/env python3
"""Export all database data to JSON files for static frontend demo."""
import json
import os
from datetime import datetime
from decimal import Decimal

from app.db import SessionLocal
from app.models import (
    User, Target, Monitor, MonitorTarget, Detection, AppLog,
    FollowingLink, MediaItem,
)

db = SessionLocal()
out_dir = "/home/harsh/insta-crm/frontend/public/demo_data"
os.makedirs(out_dir, exist_ok=True)


def rows_to_dicts(rows):
    out = []
    for r in rows:
        d = {}
        for c in r.__table__.columns:
            v = getattr(r, c.name)
            if isinstance(v, datetime):
                v = v.isoformat()
            elif isinstance(v, Decimal):
                v = float(v)
            elif isinstance(v, bytes):
                v = v.decode("utf-8", errors="replace")
            d[c.name] = v
        out.append(d)
    return out


def export(model, filename):
    rows = db.query(model).all()
    data = rows_to_dicts(rows)
    with open(os.path.join(out_dir, filename), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"✓ {filename}: {len(data)} rows")


export(User, "users.json")
export(Target, "targets.json")
export(Monitor, "monitors.json")
export(MonitorTarget, "monitor_targets.json")

# Detections: expose `detected` (ISO string) — DB column is detected_at,
# frontend reads r.detected for charts and event rows.
det_rows = rows_to_dicts(db.query(Detection).order_by(Detection.id).all())
for r in det_rows:
    r["detected"] = r.get("detected_at")
    r["date"] = (r.get("detected_at") or "")[:10] or None
with open(os.path.join(out_dir, "detections.json"), "w", encoding="utf-8") as f:
    json.dump(det_rows, f, ensure_ascii=False, indent=2)
print(f"✓ detections.json: {len(det_rows)} rows")

export(AppLog, "logs.json")
# following_links.json / media_items.json used to ship here (~900 KB) but no
# page in the demo ever reads them, so they were pure dead weight in the bundle.


def sync_media():
    """Copy every cover/avatar the demo rows point at into public/media.

    The bundle has to stand alone. Files that exist only in backend/media used
    to 404 on the real site while `vite preview` hid the problem by proxying
    /media straight to the backend — so missing files are printed loudly.
    """
    import shutil

    from app.scraper.media_store import MEDIA_DIR

    dst = "/home/harsh/insta-crm/frontend/public/media"
    os.makedirs(dst, exist_ok=True)
    wanted: set[str] = set()
    for name in os.listdir(out_dir):
        if not name.endswith(".json"):
            continue
        data = json.load(open(os.path.join(out_dir, name), encoding="utf-8"))
        for row in data if isinstance(data, list) else []:
            if not isinstance(row, dict):
                continue
            for val in row.values():
                if not isinstance(val, str):
                    continue
                if val.startswith("/media/"):
                    wanted.add(os.path.basename(val))
                elif val.startswith("http") and "/media/" in val:
                    wanted.add(os.path.basename(val.split("/media/")[-1]))

    copied, missing = 0, []
    for n in sorted(wanted):
        target = os.path.join(dst, n)
        if os.path.exists(target):
            continue
        source = os.path.join(str(MEDIA_DIR), n)
        if os.path.exists(source):
            shutil.copy2(source, target)
            copied += 1
        else:
            missing.append(n)
    print(f"✓ media: {copied} copied · {len(wanted)} referenced · {len(missing)} missing")
    for n in missing:
        print("   missing:", n)


sync_media()

db.close()
print("\n✓ Demo data exported to frontend/public/demo_data/")
