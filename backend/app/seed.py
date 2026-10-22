"""Seed essential data (admin user and default settings).

Run: python -m app.seed (from backend/ with venv).

The first super-admin password comes from ADMIN_PASSWORD. If that is not set a
random one is generated and printed once — a password that lives in the source
code is a password every reader has.
"""

import re
import secrets

from .config import settings
from .db import SessionLocal, ensure_schema
from .models import Setting, User
from .security import hash_password

ADMIN_USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,31}$")

# The migration/seed container runs as the schema owner, so it must create and
# backfill tables here. The API itself runs as a DML-only role in production.
ensure_schema()

admin_username = settings.ADMIN_USERNAME.strip().lower()
if not ADMIN_USERNAME_RE.fullmatch(admin_username):
    raise SystemExit(
        "ADMIN_USERNAME must be 3-32 characters: a-z, 0-9, dot, dash, underscore."
    )

db = SessionLocal()

if not db.query(User).filter_by(username=admin_username).first():
    import os

    from .schemas import validate_password_strength

    password = os.environ.get("ADMIN_PASSWORD") or (secrets.token_urlsafe(18) + "Aa1!")
    try:
        validate_password_strength(password)
    except ValueError as exc:
        raise SystemExit(f"ADMIN_PASSWORD rejected: {exc}") from exc
    db.add(
        User(
            username=admin_username,
            password_hash=hash_password(password),
            role="super_admin",
            active=True,
        )
    )
    print(f"Created super admin '{admin_username}' with password: {password}")
    print("Set ADMIN_PASSWORD before seeding to choose it yourself.")

defaults = {
    "day_interval": "30",
    "night_interval": "45",
    "gap_min": "3",
    "gap_max": "5",
    "fixed_times": "10:00, 14:00, 18:00",
    "day_start": "07:00",
    "night_start": "23:00",
}
for k, v in defaults.items():
    if not db.query(Setting).filter_by(key=k).first():
        db.add(Setting(key=k, value=v))

db.commit()
print("Seed done (admin & settings only).")
