# Docker deployment

This runs the real app (not the static demo): Postgres + FastAPI + Chromium,
with the React build served by nginx. Only nginx is exposed to the host; the
database and API stay on the private Compose network.

## 1. Configure secrets

```bash
cp .env.docker.example .env
```

Edit `.env` and set:

- `POSTGRES_PASSWORD` — long random database password.
- `JWT_SECRET` — at least 32 random characters.
- `ADMIN_PASSWORD` — first login for user `harsh`; 8+ chars, uppercase,
  digit, special character.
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

Open `http://localhost:8080` and sign in as `harsh` with `ADMIN_PASSWORD`.

The first start runs `python -m app.seed`. It only creates `harsh` when the
users table is empty, so changing `ADMIN_PASSWORD` later does not overwrite the
existing password.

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
To clear a false positive manually:

```bash
docker compose exec db psql -U insta_crm -d insta_crm \
  -c "DELETE FROM ip_attempts WHERE ip = '203.0.113.10';"
```

## 4. Useful commands

```bash
docker compose logs -f backend
docker compose exec backend python -m app.seed
docker compose down          # keeps volumes
docker compose down -v       # DELETES database, media, sessions
```

Backups: `db_data`, `media`, `sessions` and `profiles` are named volumes.
Back up `db_data` with `pg_dump`; copy the media volume for images.

## 5. Public deployment checklist

- Put a TLS reverse proxy / load balancer in front of port 8080.
- Set `ALLOWED_HOSTS` to the real hostname(s).
- Set `CORS_ORIGINS` to the real origin (or leave same-origin).
- Keep `APP_ENV=production`; the API refuses to start without a strong
  `JWT_SECRET`, explicit `ALLOWED_HOSTS`, and with wildcard CORS.
- Do not publish Postgres or the backend port.
- Rotate `JWT_SECRET` only when you intend to sign everyone out; a change
  invalidates all existing sessions and signed media links.
- The general API rate limiter is per process; the Compose command pins one
  worker. The login lock is shared through Postgres and works across workers.
