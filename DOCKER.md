# Docker deployment

This runs the real app (not the static demo): Postgres + FastAPI + Chromium,
with the React build served by nginx. Only nginx is exposed to the host; the
database and API stay on the private Compose network.

## 1. Configure secrets

```bash
cp .env.docker.example .env
```

Edit `.env` and set:

- `POSTGRES_PASSWORD` — long random **admin** database password (used only by
  the one-shot setup/migration jobs and manual recovery).
- `DB_APP_PASSWORD` — a different long random password. This is the only DB
  credential the running API receives. It can read/write business data but has
  no `DELETE`/DDL on the login-lock tables and cannot read the audit trail.
- `DB_MIGRATOR_PASSWORD` — a third long random password for the schema-owner
  migration/seed job. Do not give it to the API container.
- `JWT_SECRET` — at least 32 random characters.
- `LOGIN_SECURITY_KEY` — optional second password asked after a valid password.
  Leave empty to disable. It is a shared server-side secret, **not** real MFA;
  do not reuse a login password.
- `ADMIN_USERNAME` — first super-admin (default `admin`).
- `ADMIN_PASSWORD` — its password; 8+ chars, uppercase, digit, special
  character. Only used when that username does not exist yet.
- `ALLOWED_HOSTS` / `CORS_ORIGINS` — your public hostname when deploying.

Generate values:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

## 2. Start

```bash
docker compose up -d --build
docker compose ps
```

Open `http://localhost:8080` and sign in with `ADMIN_USERNAME` and
`ADMIN_PASSWORD`.

Startup is deliberately split into one-shot jobs before the API:

1. `db-setup` creates the `insta_migrator` and `insta_app` roles, upgrades
   existing table ownership, and installs the lock-audit table/function.
2. `migrate` (schema owner) runs Alembic (`python -m app.migrate`) to
   create/backfill tables, then seeds the first admin once.
3. `db-finalize` grants the API DML only, then installs the lock audit triggers.
4. `backend` starts with `insta_app`; `AUTO_SCHEMA=false`, so it has no DDL.

All three one-shot services should exit with status 0 (`docker compose ps -a`).
They are idempotent and safe to re-run on an existing `db_data` volume.

The seed only creates `ADMIN_USERNAME` when that account does not exist, so
changing `ADMIN_PASSWORD` later does not overwrite the existing password.

Health: `/health` is liveness (no DB), `/ready` is readiness (DB + scheduler,
503 while the DB is down), `/version` reports the release. Logs are JSON lines
in production; every request carries an `X-Request-ID`.

## 3. Verify the lock survives a restart

The 3-wrong-attempt username lock is stored in Postgres, not process memory:

```bash
# Enter a wrong password 3 times, then:
docker compose restart backend
# Logging in with the same username (even a correct password) still returns
# 429 with the remaining Retry-After seconds.
```

The IP layer is separate: 25 failed logins in 15 minutes lock that IP for 15
minutes; three such lockouts in 24 hours block the IP for 24 hours (`403`).
The API role cannot delete lock rows. To clear a false positive, use the admin
credential (or the migrator role), not `insta_app`:

```bash
docker compose exec db psql -U insta_crm -d insta_crm \
  -c "DELETE FROM ip_attempts WHERE ip = '203.0.113.10';"
```

Every insert/update/delete on `login_attempts` / `ip_attempts` is written to
`security_audit` by a trigger. The API role cannot read or edit that table:

```bash
docker compose exec db psql -U insta_crm -d insta_crm \
  -c "SELECT created_at, action, row_key, actor FROM security_audit ORDER BY id DESC LIMIT 20;"
```

## 4. Useful commands

```bash
docker compose logs -f backend
docker compose run --rm migrate       # schema/seed as owner
docker compose run --rm db-finalize   # re-apply grants/triggers
docker compose down          # keeps volumes
docker compose down -v       # DELETES database, media, sessions
```

Backups: `db_data`, `media`, `sessions` and `profiles` are named volumes.
Back up `db_data` with `pg_dump`; copy the media volume for profile avatars.
Posts, reels and stories are link-only, so their images are not stored.

## 5. Public deployment checklist

- For an internal team, prefer **Tailscale or Cloudflare Access/VPN** so the
  app is not publicly reachable at all. A public login page is the weakest
  option; see `ACCESS.md`.
- If you must expose it, put Cloudflare/WAF + Turnstile **and** MFA/SSO in
  front. Keep the origin firewall restricted to the edge/proxy, and keep
  Postgres/API unpublished.
- Set `ALLOWED_HOSTS` to the real hostname(s).
- Set `CORS_ORIGINS` to the real origin (or leave same-origin).
- Keep `APP_ENV=production`; the API refuses to start without a strong
  `JWT_SECRET`, explicit `ALLOWED_HOSTS`, and with wildcard CORS.
- Do not publish Postgres or the backend port.
- Rotate `JWT_SECRET` only when you intend to sign everyone out; a change
  invalidates all existing sessions and signed media links.
- The general API rate limiter is per process; the Compose command pins one
  worker. The login lock is shared through Postgres and works across workers.
