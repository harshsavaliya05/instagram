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
export(Detection, "detections.json")
export(AppLog, "logs.json")
export(FollowingLink, "following_links.json")
export(MediaItem, "media_items.json")

db.close()
print("\n✓ Sab data export ho gaya → frontend/public/demo_data/")
