"""Apply database migrations. Safe to run on every deploy.

Run as the schema owner (in Docker that is the one-shot ``migrate`` service):

    cd backend && .venv/bin/python -m app.migrate

Behaviour:

- no ``users`` table and no ``alembic_version`` -> fresh install: create the
  baseline schema, then stamp it as revision ``20261022_0001``;
- tables exist but no ``alembic_version`` -> existing install: apply the same
  idempotent backfills, then stamp the baseline instead of failing on
  "table already exists";
- ``alembic_version`` exists -> normal ``upgrade head``.

The Alembic baseline is empty on purpose (see that revision's docstring).
"""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect

from . import models  # noqa: F401  (registers tables on Base.metadata)
from .config import settings
from .db import engine, ensure_schema

BACKEND_DIR = Path(__file__).resolve().parent.parent


def _config() -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    # configparser interpolates '%', so a URL-encoded password must be escaped.
    cfg.set_main_option("sqlalchemy.url", settings.DATABASE_URL.replace("%", "%%"))
    return cfg


def main() -> None:
    cfg = _config()
    inspector = inspect(engine)
    has_version = inspector.has_table("alembic_version")

    if not has_version:
        print("No migration history found: creating/backfilling the baseline schema...")
        ensure_schema()
        command.stamp(cfg, "head")
        print("Baseline stamped at head.")

    command.upgrade(cfg, "head")
    print("Database schema is up to date.")


if __name__ == "__main__":
    main()
