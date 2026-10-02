import app.main  # noqa
from app.scraper import browser, checker, detect, ig_client, media_store, pool, scheduler, worker  # noqa
from app.db import Base, engine

Base.metadata.create_all(bind=engine)
import sqlalchemy as sa

with engine.connect() as c:
    tables = sorted(r[0] for r in c.execute(sa.text("SELECT tablename FROM pg_tables WHERE schemaname='public'")))
    print("TABLES:", tables)
    assert "media_items" in tables and "profile_checks" in tables and "following_links" in tables
    cols = [r[0] for r in c.execute(sa.text("SELECT column_name FROM information_schema.columns WHERE table_name='detections'"))]
    print("DETECTION COLS:", sorted(cols))
    assert "person" in cols and "old_text" in cols and "new_text" in cols
print("IMPORT+TABLES OK")
