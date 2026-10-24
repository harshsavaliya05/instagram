# Operations: TLS, backups and monitoring

This is the production runbook for the Docker Compose stack. Day-to-day
deployment steps live in [DOCKER.md](DOCKER.md); this file covers the three
pieces that keep a real installation alive: HTTPS, recoverable data, and
visibility when something breaks.

```
Internet / LAN
      │  :80 / :443
      ▼
   ┌────────┐        TLS termination, automatic certificates
   │ Caddy  │
   └───┬────┘
       │ private Compose network
       ▼
   ┌────────┐        static React build + /api proxy
   │ nginx  │
   └───┬────┘
       ▼
   ┌────────┐        FastAPI + scheduler + /metrics
   │backend │◄──────────── Prometheus (monitoring profile)
   └───┬────┘
       ▼
   ┌────────┐        PostgreSQL 16
   │   db   │◄──────────── backup sidecar (pg_dump + media tar)
   └────────┘
```

Only Caddy publishes ports (`80`, `443`, `443/udp`). nginx binds to
`127.0.0.1:${APP_PORT}` for local debugging, and Prometheus/Grafana bind to
`127.0.0.1`. Postgres and the API are never published.

---

## 1. HTTPS

### Public domain (Let's Encrypt)

1. Point an `A` (and `AAAA` if you use IPv6) record for the hostname at the
   server. Do not put a proxy/CDN in front for the first issuance unless you
   know how its HTTP-01 forwarding works.
2. Open inbound TCP `80` and `443` (and UDP `443` for HTTP/3) in the firewall.
3. In `.env`:

   ```dotenv
   APP_DOMAIN=crm.example.com
   CADDYFILE=Caddyfile
   ALLOWED_HOSTS=crm.example.com,localhost
   CORS_ORIGINS=https://crm.example.com
   ```

4. Start or recreate the edge:

   ```bash
   docker compose up -d caddy
   docker compose logs -f caddy
   ```

Caddy obtains the certificate on first request and renews it in the
background. Certificates and account keys live in the `caddy_data` volume —
keep that volume, and include it in host-level disaster recovery if you want
to avoid re-issuing after a rebuild.

Test issuance without burning the production rate limit:

```bash
# .env: ACME_CA=https://acme-staging-v02.api.letsencrypt.org/directory
docker compose up -d --force-recreate caddy
# then remove ACME_CA and recreate once DNS/ports are proven.
```

`deploy/Caddyfile` also sends HSTS (`max-age=31536000; includeSubDomains`).
Only enable HSTS on a domain you intend to keep on HTTPS.

### Local / LAN (internal CA)

The default configuration is `CADDYFILE=Caddyfile.local` and
`APP_DOMAIN=localhost`. Caddy issues a certificate from its own CA, so no
public DNS or open ports are needed:

```bash
docker compose up -d caddy
# open https://localhost
```

The browser warns once because the local root is not trusted. To remove the
warning, copy the root out and install it in your OS/browser trust store:

```bash
docker compose cp caddy:/data/caddy/pki/authorities/local/root.crt \
  ./caddy-local-root.crt
```

- **Windows:** double-click the `.crt` → *Install Certificate* → *Local
  Machine* → *Trusted Root Certification Authorities*.
- **macOS:** Keychain Access → *System* → import → *Always Trust*.
- **Linux (Debian/Ubuntu):**
  `sudo cp caddy-local-root.crt /usr/local/share/ca-certificates/ && sudo update-ca-certificates`

`caddy-local-root.crt` is git-ignored. Regenerating the `caddy_data` volume
creates a new CA, so reinstall the root afterwards.

### Behind Cloudflare or another CDN

Either let Caddy terminate TLS directly (DNS-only / grey cloud), or use a
Cloudflare Origin Certificate and set the CDN SSL mode to **Full (strict)**.
Do not use **Flexible**: it sends plain HTTP to the origin and defeats the
purpose. If you keep the CDN proxy on, HTTP-01 issuance needs to be allowed
through, or switch Caddy to a DNS challenge (not configured here).

### Verify

```bash
curl -sS -D - -o /dev/null https://crm.example.com/health
curl -sS https://crm.example.com/ready
# Expect: HTTP/2 200, strict-transport-security, no Server header.
```

---

## 2. Backups

The `backup` Compose service runs `deploy/backup.sh` every
`BACKUP_INTERVAL_HOURS` (default 24). Each run writes:

| File | Contents |
| --- | --- |
| `backups/insta-crm-db-<UTC>.dump` | `pg_dump -Fc` of the whole database |
| `backups/insta-crm-media-<UTC>.tar.gz` | avatars/screenshots from the `media` volume |

Both are checked before being kept (`pg_restore --list`, `tar -tzf`). Files
older than `BACKUP_KEEP_DAYS` (default 14) are removed, and only files with
the `insta-crm-` prefix are touched.

**Not backed up on purpose:** `sessions` and `profiles` contain live Instagram
login state. Copying them increases the blast radius and they cannot be
restored into a different browser fingerprint reliably; after a disaster,
log in to Instagram again from the Sessions page.

### Setup

```bash
mkdir -p backups
# The sidecar runs as root only inside its own container so it can read the
# API's 0600 media files; it chowns every finished dump back to these IDs.
# Use your host user so ./backups stays readable without sudo:
id -u   # -> BACKUP_UID
id -g   # -> BACKUP_GID
docker compose up -d backup
docker compose logs -f backup
```

The first backup runs immediately, then every interval. A run writes a hidden
`.last-success` marker only after the database dump, media archive and
integrity checks all pass. `docker compose ps backup` reports **unhealthy**
when that marker is older than the interval plus three hours, so a silently
failing backup (including media permissions) is visible without digging
through logs. Backups are stored on the same disk as the database, so **also
copy them off the host** (see below).

### Restore (destructive)

```bash
./deploy/restore.sh backups/insta-crm-db-20261022T020000Z.dump
```

The script refuses while a scraping cycle is active, requires you to type
`RESTORE`, verifies the archive, stops the API and the backup sidecar,
terminates remaining DB sessions, restores in one transaction, runs Alembic to
apply any migrations newer than the dump, re-applies grants/triggers
(`db-finalize`), and starts them again. If it fails, the API stays stopped so
nobody writes to a half-restored database.

> If the handover ZIP was unpacked with a tool that drops the executable bit
> (`unzip` on some systems, Windows Explorer), run `chmod +x deploy/*.sh` once,
> or call the script as `sh deploy/restore.sh ...`.

Restore into a running stack (the roles must already exist). On a brand-new
host, run `docker compose up -d --build` once, let the one-shot setup finish,
and only then restore.

Restore media separately (stop the API first so no file is written mid-extract):

```bash
docker compose stop backend
docker run --rm \
  -v insta-crm_media:/media \
  -v "$PWD/backups:/backups:ro" \
  alpine sh -c 'rm -rf /media/* && tar -xzf /backups/insta-crm-media-<UTC>.tar.gz -C /media'
docker compose start backend
```

The volume name is `<compose-project>_media`; this repo sets
`name: insta-crm`, so it is `insta-crm_media`.

### Off-site copy

A backup on the same disk does not survive disk loss or ransomware. Copy the
directory nightly from the host (cron/systemd timer), for example with rclone:

```bash
rclone copy ./backups remote:insta-crm-backups \
  --include 'insta-crm-*' --min-age 23h
```

Keep at least one copy outside the provider/account that runs the app. Encrypt
before uploading if the remote is third-party: the dumps contain password
hashes and private monitoring data (`age`, `gpg`, or an encrypted bucket).

### Restore drill

Quarterly, restore the newest dump into a throwaway database and count rows —
a backup you have never restored is only a hope:

```bash
createdb insta_crm_drill
pg_restore -d insta_crm_drill --no-owner --no-privileges \
  backups/insta-crm-db-<UTC>.dump
psql -d insta_crm_drill -c 'SELECT count(*) FROM targets;'
dropdb insta_crm_drill
```

### Native (non-Docker) backup

The same script works with libpq tools:

```bash
export PGHOST=localhost PGUSER=insta_migrator PGDATABASE=insta_crm
export BACKUP_DIR="$PWD/backups" MEDIA_DIR=backend/media
# Set PGPASSWORD in your shell/secret manager first; never commit it.
sh deploy/backup.sh
```

---

## 3. Monitoring

### Metrics

The API exposes Prometheus text format at `/metrics` on the private network.
nginx returns **404** for `/metrics`, so it is not reachable from the internet.
If the backend network is shared with unrelated containers, set
`METRICS_TOKEN` and configure `authorization` in
`deploy/monitoring/prometheus.yml` (see the comment there). Put the token in
`deploy/monitoring/metrics-token` (git-ignored) and `chmod 644` it so the
Prometheus container's `nobody` user can read it.

| Series | Meaning |
| --- | --- |
| `insta_crm_http_requests_total{method,route,status}` | request count by route **template** |
| `insta_crm_http_request_duration_seconds` | latency histogram |
| `insta_crm_db_up` | 1 when `SELECT 1` succeeds |
| `insta_crm_db_pool_checked_out` / `..._size` | connection pool pressure |
| `insta_crm_scheduler_paused` / `..._cycle_active` | scheduler state |
| `insta_crm_scheduler_heartbeat_age_seconds` | seconds since the running cycle last reported progress |
| `insta_crm_build_info{version,commit}` | deployed release |

Unmatched URLs collapse to `route="unmatched"`, so a scanner cannot create
unbounded label values.

### Prometheus + Grafana (optional profile)

```bash
docker compose --profile monitoring up -d
```

- Prometheus: <http://127.0.0.1:9090> (targets, alerts, PromQL)
- Grafana: <http://127.0.0.1:3001> — admin / `GRAFANA_PASSWORD`

Both bind to localhost. On a remote server, use an SSH tunnel:

```bash
ssh -L 3001:127.0.0.1:3001 -L 9090:127.0.0.1:9090 user@server
```

The Prometheus datasource is provisioned automatically. Useful starting
queries:

```promql
# request rate by status class
sum(rate(insta_crm_http_requests_total[5m])) by (status)

# 5xx ratio
sum(rate(insta_crm_http_requests_total{status=~"5.."}[5m]))
  / clamp_min(sum(rate(insta_crm_http_requests_total[5m])), 0.001)

# p95 latency
histogram_quantile(0.95,
  sum(rate(insta_crm_http_request_duration_seconds_bucket[5m])) by (le))

# DB pool saturation
insta_crm_db_pool_checked_out / insta_crm_db_pool_size
```

Alert rules live in `deploy/monitoring/alerts.yml`: API down, database down,
5xx rate > 5 %, p95 > 2 s, pool saturated, scraping cycle with no heartbeat
for 15 minutes. Prometheus shows them under *Alerts*; to receive email/Slack,
add Alertmanager and point `alerting.alertmanagers` at it.

### Uptime monitoring (external)

A Prometheus inside the same host cannot tell you the host is down. Add a free
external monitor (UptimeRobot, BetterStack, Healthchecks) against:

```
https://crm.example.com/ready
```

Expect HTTP 200 with `"ready":true`; alert on two consecutive failures. Use
`/health` if you deliberately want to ignore a database outage.

### Error tracking (optional)

Set `SENTRY_DSN` (and optionally `SENTRY_TRACES_SAMPLE_RATE`, e.g. `0.05`) in
`.env`, then `docker compose up -d backend`. Errors and unhandled exceptions
are sent with the request ID; PII is disabled. Leave it empty to disable.

### Logs

Production logs are one JSON object per line with `request_id`, method, path,
status and latency:

```bash
docker compose logs -f backend | jq -c 'select(.level=="ERROR")'
```

Access logs skip `/health`, `/ready` and `/metrics` to keep signal high.

---

## 4. Runbook

| Symptom | First checks |
| --- | --- |
| Site does not load | `docker compose ps`; `docker compose logs caddy frontend`; DNS/ports 80+443; certificate state in `docker compose logs caddy` |
| 502/504 from Caddy | `docker compose logs backend`; `curl` the backend healthcheck inside the network; DB reachable? |
| `/ready` returns 503 | Postgres container healthy? `docker compose logs db`; disk space; `insta_crm_db_up` |
| Everyone gets 429 | Check the client IP seen in logs (must not be Caddy's). Confirm `set_real_ip_from` still matches the Docker network and that nginx is not published publicly. |
| Scraping seems stuck | Cycle page; `insta_crm_scheduler_heartbeat_age_seconds`; backend logs. Do not restart mid-cycle unless the heartbeat is stale. |
| Backup log shows an error | Check free disk space and DB credentials; fix, then run `docker compose restart backup` to retry immediately. |
| Need to move hosts | Copy `.env`, `backups/`, `media` (and `caddy_data` if you want the same certs), then `docker compose up -d --build`, then restore the newest dump if the DB volume is not moved. |

### Security notes

- `.env`, `backups/`, `caddy-local-root.crt` and
  `deploy/monitoring/metrics-token` are git-ignored. The handover ZIP contains
  none of them.
- Backups contain password hashes and private monitoring data: keep the
  directory `700`, never commit it, and encrypt off-site copies.
- Grafana defaults to `admin`/`admin` if `GRAFANA_PASSWORD` is unset. Set it,
  and keep port 3001 on localhost.
- Rotate `JWT_SECRET` only when you intend to sign everyone out; it also
  invalidates signed media links.
