from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker

from .config import settings

engine = create_engine(
    settings.DATABASE_URL,
    pool_pre_ping=True,
    pool_size=10,      # matches the anyio threadpool cap set in main.py
    max_overflow=5,    # 15 total: threads can never outnumber connections
    pool_recycle=1800,  # recycle idle conns before Postgres/proxy drops them
    # Hand the newest connection back first: idle workers keep fewer sockets.
    pool_use_lifo=True,
    # Wait longer before giving up: a burst should queue, not fail.
    # main.py turns an exhausted pool into a clean 503 + Retry-After.
    pool_timeout=30,
    # Visible in pg_stat_activity as "insta-crm", so slow queries can be
    # traced back to this service without guessing. connect_timeout keeps a
    # dead database from parking request threads (and metric scrapes) for the
    # OS TCP timeout.
    connect_args={"application_name": "insta-crm", "connect_timeout": 5},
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
    """Create tables + backfill columns/indexes added after first deploy.

    Production schema changes belong in Alembic (``python -m app.migrate``).
    This helper keeps local development and single-container installs working
    without an extra step; every statement must stay idempotent.
    """
    # Columns added after the original schema. Checked against the live table
    # first: `ADD COLUMN IF NOT EXISTS` still takes an ACCESS EXCLUSIVE lock in
    # PostgreSQL, which would block the running API for a no-op statement.
    columns: dict[str, dict[str, str]] = {
        "detections": {
            "person": "VARCHAR(128) DEFAULT ''",
            "old_text": "TEXT DEFAULT ''",
            "new_text": "TEXT DEFAULT ''",
            "taken_at": "INTEGER DEFAULT 0",
        },
        "following_links": {"pic_url": "VARCHAR(1000) DEFAULT ''"},
        "targets": {
            "avatar_hash": "VARCHAR(16) DEFAULT ''",
            "avatar_pending": "VARCHAR(16) DEFAULT ''",
            "last_post_code": "VARCHAR(32) DEFAULT ''",
            "last_post_at": "INTEGER DEFAULT 0",
            "anchor_trail": "TEXT DEFAULT '[]'",
        },
        "users": {"token_version": "INTEGER DEFAULT 0"},
    }
    # Composite indexes for the hot list pages (Activity, History, media and
    # following diffs). The single-column indexes still cover narrow filters;
    # these stop a sort over the whole table once history grows.
    indexes = [
        "CREATE INDEX IF NOT EXISTS ix_detections_account_time"
        " ON detections (account, detected_at DESC)",
        "CREATE INDEX IF NOT EXISTS ix_detections_type_time"
        " ON detections (type, detected_at DESC)",
        "CREATE INDEX IF NOT EXISTS ix_media_target_taken"
        " ON media_items (target_id, taken_at DESC)",
        "CREATE INDEX IF NOT EXISTS ix_following_target_removed"
        " ON following_links (target_id, removed)",
        "CREATE INDEX IF NOT EXISTS ix_profile_target_checked"
        " ON profile_checks (target_id, checked_at DESC)",
    ]
    with engine.begin() as conn:
        # A migration must fail fast instead of hanging a deploy behind an
        # idle-in-transaction connection that is holding a table lock.
        conn.execute(text("SET LOCAL lock_timeout = '15s'"))
        Base.metadata.create_all(bind=conn)
        inspector = inspect(conn)
        for table, wanted in columns.items():
            if not inspector.has_table(table):
                continue
            existing = {c["name"] for c in inspector.get_columns(table)}
            for name, ddl in wanted.items():
                if name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
        for sql in indexes:
            conn.execute(text(sql))


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
