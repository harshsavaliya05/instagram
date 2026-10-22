# Maintenance scripts

Operational one-offs. Run them **as modules from `backend/`** so `app.*` imports
resolve:

```bash
cd backend

.venv/bin/python -m scripts.repair_media     # re-fetch broken media files
.venv/bin/python -m scripts.prune_media      # delete rows/files no longer used
.venv/bin/python -m scripts.restore_media    # restore from a backup manifest
.venv/bin/python -m scripts.fill_pics        # backfill profile avatars
.venv/bin/python -m scripts.export_demo_data # write frontend/public/demo_data
.venv/bin/python -m scripts.zip_dist         # zip the built frontend
```

All of them read `backend/.env` (database connection, media settings) through
the normal application config. Back up the database and `backend/media/` before
running anything that deletes.
