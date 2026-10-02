"""Seed demo data. Run once: python -m app.seed (from backend/ with venv)."""

from .db import Base, SessionLocal, engine
from .models import AppLog, Monitor, MonitorTarget, Setting, Target, User
from .security import hash_password

Base.metadata.create_all(bind=engine)
db = SessionLocal()

if not db.query(User).filter_by(username="admin").first():
    db.add(User(username="admin", password_hash=hash_password("admin123"), role="super_admin", active=True))

targets = [
    ("diamond_house_mumbai", "active", 57, "128K", "312", "Certified diamonds · Mumbai · Daily catalog updates", "Monitor 01", "6 min ago", "New post · 12 min ago"),
    ("surat_diamond_hub", "active", 132, "89K", "540", "Surat diamond auctions · Weekly lots", "Monitor 02", "9 min ago", "New story · 38 min ago"),
    ("precious_stones_goa", "active", 89, "45K", "210", "Gemstones and jewellery · Goa", "Monitor 02", "14 min ago", "Name changed · 2 h ago"),
    ("gem_traders_delhi", "active", 44, "32K", "188", "Wholesale gems · Delhi · New arrivals weekly", "Monitor 01", "6 min ago", "Deleted post · 5 h ago"),
    ("jaipur_gems_palace", "active", 210, "210K", "720", "Heritage jewellery · Jaipur · Festival collections", "Monitor 03", "21 min ago", "New post · 1 d ago"),
    ("antwerp_diamond_co", "private", 0, "—", "—", "Account turned private · stats unavailable", "Monitor 03", "31 min ago", "Account turned private"),
    ("old_diamond_dealer", "not_found", 0, "—", "—", "Account not found · possibly renamed", "Monitor 04", "44 min ago", "Account not found · renamed?"),
    ("kohinoor_gems", "active", 76, "67K", "290", "Daily price stories · Certified stones", "Monitor 04", "9 min ago", "New story · 3 h ago"),
]
for u, st, posts, fol, fing, bio, mon, chk, act in targets:
    if not db.query(Target).filter_by(username=u).first():
        db.add(Target(username=u, status=st, posts=posts, followers=fol, following=fing, bio=bio, monitor=mon, last_check=chk, last_activity=act))

monitors = [
    ("Monitor 01", "monitor01@example.com", "Live", "6 min ago",
     ["diamond_house_mumbai", "gem_traders_delhi", "kohinoor_gems", "jaipur_gems_palace", "surat_diamond_hub"]),
    ("Monitor 02", "monitor02@example.com", "Live", "9 min ago",
     ["surat_diamond_hub", "precious_stones_goa", "kohinoor_gems", "gem_traders_delhi", "jaipur_gems_palace"]),
    ("Monitor 03", "monitor03@example.com", "Live", "14 min ago",
     ["jaipur_gems_palace", "antwerp_diamond_co", "precious_stones_goa", "kohinoor_gems", "gem_traders_delhi"]),
    ("Monitor 04", "monitor04@example.com", "Expiring", "31 min ago",
     ["kohinoor_gems", "old_diamond_dealer", "antwerp_diamond_co", "jaipur_gems_palace"]),
]
for name, login_user, status, chk, tlist in monitors:
    m = db.query(Monitor).filter_by(name=name).first()
    if not m:
        m = Monitor(name=name, login_user=login_user, status=status, last_check=chk)
        db.add(m)
        db.flush()
    for tu in tlist:
        t = db.query(Target).filter_by(username=tu).first()
        if t and not db.query(MonitorTarget).filter_by(monitor_id=m.id, target_id=t.id).first():
            db.add(MonitorTarget(monitor_id=m.id, target_id=t.id))

defaults = {
    "day_interval": "30", "night_interval": "45", "gap_min": "3", "gap_max": "5",
    "fixed_times": "10:00, 14:00, 18:00", "day_start": "07:00", "night_start": "23:00",
}
for k, v in defaults.items():
    if not db.query(Setting).filter_by(key=k).first():
        db.add(Setting(key=k, value=v))

for msg, tone in [
    ("Cycle 48 finished · 18 targets checked · 2 new items", "ok"),
    ("Monitor 04 session expiring · replacement suggested", "warn"),
    ("Cycle 47 finished · 18 targets checked · 0 new items", "ok"),
    ("precious_stones_goa display name changed · flagged", "warn"),
    ("Cycle 46 finished · 18 targets checked · 3 new items", "ok"),
]:
    if not db.query(AppLog).filter_by(message=msg).first():
        db.add(AppLog(tone=tone, message=msg))

db.commit()
print("Seed done.")
