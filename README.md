# Insta CRM

A private Instagram monitoring console. It watches a fixed list of **public**
accounts, records what changed (posts, reels, stories, profile edits, username
changes, following/unfollowing, deletions), and keeps a complete audit trail.

Built for one trusted team on a private network — not a public SaaS.

> **Authorised use only.** Monitor accounts you own or have permission to
> track. The app never posts, follows, likes, comments, or sends DMs; it only
> reads public profile data.

---

## Features

| Area | What it does |
| --- | --- |
| **Targets** | Accounts under watch, with per-target status and last activity |
| **Activity** | All detections with filters (account, type, date range), pagination and a click-to-load Instagram preview for posts/reels |
| **Watchlist** | Pinned targets with their latest movements |
| **Sessions** | Instagram browser sessions, login health and expiry |
| **History** | Searchable detection history with Excel export |
| **Cycle** | Live scheduler view: current monitor, current target, following-list progress |
| **Settings** | Day/night rhythm, scraper logs, team members, access control |
| **Security** | Password + optional server-side second key, DB-backed login lock, IP lock, signed media links, audit log |

The scraper runs as a background scheduler inside the API process. Day/night
intervals, pause/resume, and the human-like pacing between targets are all
configurable from Settings.

### Following-list rule (why numbers may differ from Instagram)

A following list is only **stored** when the harvest reaches at least **95%** of
the count the profile shows. Instagram caps/truncates very large lists, so 100%
is often impossible. A shorter harvest is never saved and never produces an
"unfollowed" detection — it cools down and retries on the next cycle. This
prevents invented removals.

---

## Stack

| Layer | Technology |
| --- | --- |
| Backend | Python 3.12+ · FastAPI · SQLAlchemy 2 · Pydantic v2 |
| Database | PostgreSQL 16 |
| Scraper | Playwright (Chromium) with a human-pacing layer |
| Frontend | React 19 · TypeScript · Vite · Tailwind CSS 4 |
| Serving | Caddy (TLS) → nginx (static build + API proxy) |
| Packaging | Docker Compose (`db`, one-shot migration jobs, `backend`, `frontend`, TLS/backup/monitoring services) |
| Observability | Prometheus metrics, alert rules, optional Grafana and Sentry |

---

## Repository layout

```
.
├── backend/
│   ├── app/
│   │   ├── routers/          # auth, targets, data, sessions, schedule
│   │   ├── scraper/          # scheduler, worker, checker, browser, detection
│   │   ├── config.py         # environment settings
│   │   ├── models.py         # SQLAlchemy models
│   │   ├── security.py       # JWT, hashing, rate limits
│   │   └── main.py           # FastAPI app + startup
│   ├── alembic/              # versioned schema migrations
│   ├── scripts/              # operational utilities (media repair, export)
│   ├── tests/                # offline unit tests (no network, no DB)
│   ├── Dockerfile
│   ├── requirements.txt
│   └── .env.example          # required backend configuration
├── frontend/
│   ├── src/
│   │   ├── pages/            # Dashboard, Activity, Watchlist, Cycle, ...
│   │   ├── components/
│   │   └── lib/
│   ├── Dockerfile
│   ├── nginx.conf            # CSP, security headers, API proxy
│   └── .env.example
├── deploy/                   # Caddy TLS, backup/restore, monitoring configs
├── backups/                  # runtime dumps (git-ignored, only .gitkeep tracked)
├── docker-compose.yml        # production-style stack
├── .env.docker.example       # template for the Compose stack
├── DOCKER.md                 # step-by-step deployment guide
├── OPERATIONS.md             # TLS, backups and monitoring runbook
├── SECURITY.md               # threat model and hardening notes
├── ACCESS.md                 # putting the app behind Tailscale / Cloudflare Access
├── PRODUCT.md                # product scope
└── DESIGN.md                 # UI conventions
```

---

## Quick start (Docker)

```bash
cp .env.docker.example .env      # then edit the values
docker compose up -d --build
```

Open <https://localhost> (the default local Caddy certificate; the browser warns
until you trust it) and sign in with `ADMIN_USERNAME` (default `admin`) and the
`ADMIN_PASSWORD` from `.env`.

The Compose stack runs one-shot jobs before the API: database roles, schema
migration + seed, then grants. See **[DOCKER.md](DOCKER.md)** for every variable,
the role separation, and verification steps.

HTTPS, scheduled backups with a tested restore script, and Prometheus/Grafana
monitoring are covered in **[OPERATIONS.md](OPERATIONS.md)**.

---

## Local development

### 1. Database

Any PostgreSQL 16 instance works. Create an empty database (default name
`insta_crm`) and point `backend/.env` at it. In development
`AUTO_SCHEMA=true`, so the API creates/backfills tables on startup.

### 2. Backend

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/playwright install chromium

cp .env.example .env             # set DB_* and JWT_SECRET
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

The first run seeds the super-admin from `ADMIN_USERNAME` (default `admin`).
Its password comes from `ADMIN_PASSWORD`; if unset, a random one is generated
and printed once in the console.

Schema changes are applied with Alembic:

```bash
.venv/bin/python -m app.migrate     # safe to run on every deploy
```

### 3. Frontend

```bash
cd frontend
cp .env.example .env
npm ci
npm run dev                      # http://localhost:3000
```

`VITE_API_URL` points at the API (`http://localhost:8000`). Setting
`VITE_DEMO_MODE=true` serves the static demo data from `public/demo_data`
instead of the backend.

---

## Configuration

Backend values live in `backend/.env` (or the environment). The important ones:

| Variable | Purpose |
| --- | --- |
| `DB_HOST` / `DB_PORT` / `DB_NAME` / `DB_USER` / `DB_PASSWORD` | PostgreSQL connection |
| `DB_URL` | Full connection URL; wins over the parts above |
| `JWT_SECRET` | Token signing key. Required in production; generated and stored locally otherwise |
| `JWT_EXPIRE_MINUTES` | Session lifetime (default 720) |
| `LOGIN_SECURITY_KEY` | Optional second password after a valid login. Shared secret, **not** MFA |
| `CORS_ORIGINS` | Allowed browser origins (default `http://localhost:3000`) |
| `APP_ENV` | `development` or `production` (docs off, HSTS on, no wildcard CORS) |
| `AUTO_SCHEMA` | `true` in dev; `false` in Docker (migration job owns the schema) |
| `ALLOWED_HOSTS` | Comma-separated host allow-list |
| `TRUST_PROXY` | Enable only when a proxy you control overwrites `X-Forwarded-For` |
| `MAX_TARGETS` | Upper bound on monitored accounts |
| `ADMIN_USERNAME` | First super-admin created by the seed (default `admin`) |
| `LOG_LEVEL` | `INFO` normally; `DEBUG` only while diagnosing |
| `LOG_JSON` | Force JSON logs in development (automatic in production) |
| `APP_VERSION` / `GIT_SHA` | Reported by `/version`; set by CI on release |
| `METRICS_TOKEN` | Optional bearer token for the private `/metrics` endpoint |
| `SENTRY_DSN` / `SENTRY_TRACES_SAMPLE_RATE` | Optional error reporting and tracing |

Frontend values live in `frontend/.env`:

| Variable | Purpose |
| --- | --- |
| `VITE_API_URL` | API base URL (empty = same origin) |
| `VITE_DEMO_MODE` | `true` serves bundled demo JSON instead of the API |

Never commit real `.env` files. Both `backend/.env` and `frontend/.env` are
git-ignored; only the `.example` templates are tracked.

---

## Operations

Every request carries an `X-Request-ID` (the caller may supply one) and is
logged with method, path, status and latency. Production logs are one JSON
object per line, ready for `docker logs`, Loki, CloudWatch or Datadog.

| Endpoint | Purpose |
| --- | --- |
| `/health` | Liveness: process is up, no database call — used by the container healthcheck |
| `/ready` | Readiness: database reachable + scheduler state; returns **503** when the DB is down |
| `/version` | App version, git commit and Python version |
| `/metrics` | Prometheus exposition; private (nginx returns 404, Prometheus scrapes the API directly) |

TLS termination, scheduled backups/restore and the optional Prometheus/Grafana
stack are documented in **[OPERATIONS.md](OPERATIONS.md)**.

Schema changes are versioned with Alembic. The Docker `migrate` service runs
the same command automatically before the API starts:

```bash
cd backend && .venv/bin/python -m app.migrate
```

## Tests and checks

```bash
# backend unit tests (offline: no network, no database)
cd backend && .venv/bin/python -m pytest tests

# frontend type-check + production build
cd frontend && npm run build

# frontend lint
cd frontend && npm run lint
```

`backend/scripts/` holds maintenance utilities (media repair/prune, demo data
export). Run them as modules from `backend/`, e.g.:

```bash
cd backend && .venv/bin/python -m scripts.repair_media
```

---

## Security

- Password hashing with bcrypt; JWT sessions; DB-backed username lock and IP lock.
- The Docker stack runs the API with a **DML-only** database role; migrations and
  seeding use a separate schema owner. `AUTO_SCHEMA=false` in production.
- Media is served through short-lived signed links.
- CSP and security headers are set in `frontend/nginx.conf`; the Instagram
  preview is click-to-load and sandboxed.
- No credentials are stored in git history; all runtime secrets live in
  git-ignored env files.

See **[SECURITY.md](SECURITY.md)** for the full threat model and
**[ACCESS.md](ACCESS.md)** for putting the app behind Tailscale or Cloudflare
Access.

---

## Deployment

- **Docker Compose (recommended):** [DOCKER.md](DOCKER.md)
- **Single-container / Space image:** [deploy/space-README.md](deploy/space-README.md)

Caddy publishes `80`/`443` and terminates HTTPS. nginx (`APP_PORT`, default
`8080`) and the monitoring UIs bind to `127.0.0.1` for local access only; the
database and API stay on the private Compose network.

---

## Ownership

Internal project. Source and data are private; do not redistribute without
permission.
