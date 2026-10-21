from sqlalchemy import create_engine, text
from sqlalchemy.orm import declarative_base, sessionmaker

from .config import settings

engine = create_engine(
    settings.DATABASE_URL,
    pool_pre_ping=True,
    pool_size=10,      # matches the anyio threadpool cap set in main.py
    max_overflow=5,    # 15 total: threads can never outnumber connections
    pool_recycle=1800,  # recycle idle conns before Postgres/proxy drops them
    # Wait longer before giving up: a burst should queue, not fail.
    # main.py turns an exhausted pool into a clean 503 + Retry-After.
    pool_timeout=30,
)
# expire_on_commit=False: the checker commits mid-check to RELEASE the pooled
# connection during long human pauses (30-60s story wait, multi-minute
# following scroll). Without it every attribute read after that commit would
# silently re-open a transaction and re-pin the very connection we just freed.
SessionLocal = sessionmaker(
    bind=engine, autoflush=False, autocommit=False, expire_on_commit=False
)
Base = declarative_base()


def ensure_schema() -> None:
    """Create tables + backfill columns added after first deploy.

    create_all() never alters existing tables, so every new column needs
    an explicit idempotent ALTER. Add future columns here, not ad-hoc.
    """
    Base.metadata.create_all(bind=engine)
    alters = [
        "ALTER TABLE detections ADD COLUMN IF NOT EXISTS person VARCHAR(128) DEFAULT ''",
        "ALTER TABLE detections ADD COLUMN IF NOT EXISTS old_text TEXT DEFAULT ''",
        "ALTER TABLE detections ADD COLUMN IF NOT EXISTS new_text TEXT DEFAULT ''",
        "ALTER TABLE following_links ADD COLUMN IF NOT EXISTS pic_url VARCHAR(1000) DEFAULT ''",
        "ALTER TABLE targets ADD COLUMN IF NOT EXISTS avatar_hash VARCHAR(16) DEFAULT ''",
        "ALTER TABLE targets ADD COLUMN IF NOT EXISTS avatar_pending VARCHAR(16) DEFAULT ''",
        "ALTER TABLE detections ADD COLUMN IF NOT EXISTS taken_at INTEGER DEFAULT 0",
        "ALTER TABLE targets ADD COLUMN IF NOT EXISTS last_post_code VARCHAR(32) DEFAULT ''",
        "ALTER TABLE targets ADD COLUMN IF NOT EXISTS last_post_at INTEGER DEFAULT 0",
        "ALTER TABLE targets ADD COLUMN IF NOT EXISTS anchor_trail TEXT DEFAULT '[]'",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS token_version INTEGER DEFAULT 0",
    ]
    with engine.begin() as conn:
        for sql in alters:
            conn.execute(text(sql))


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
