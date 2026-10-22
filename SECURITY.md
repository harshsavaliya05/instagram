# Security notes

This app is a single-tenant internal dashboard (FastAPI + Postgres + React).
Controls below are enforced in code. They reduce risk; they are not a claim that
the system is unhackable.

## Enforced

- **Auth**: bcrypt passwords, HS256 JWTs with `exp`/`sub`/`ver`, Bearer only.
  New/reset app passwords must be at least 8 characters with 1 uppercase letter,
  1 number and 1 special character. Unknown usernames pay the same bcrypt cost
  so timing does not reveal whether an account exists.
- **Optional second password**: when `LOGIN_SECURITY_KEY` is set, the API asks
  for an additional shared secret **after** the password is valid, and only then
  issues a JWT. The value is server-side only, compared with
  `hmac.compare_digest`, and empty disables the step. A missing key is not
  counted as a password failure; a wrong key uses the same username/IP
  counters as a wrong password. This is **not MFA**: it is one shared secret,
  not an authenticator/passkey. If it leaks, it adds no protection.
- **Login lockout**: 3 wrong attempts lock that username globally for 60
  seconds. The lock is not tied to an IP or device, so using another
  browser/device does not reset it; it also avoids locking every user behind a
  shared office/NAT IP. State lives in the Postgres `login_attempts` table with
  `SELECT ... FOR UPDATE`; the attempt is **reserved atomically before bcrypt**,
  so concurrent requests cannot all pass the pre-check and get extra password
  guesses. A backend restart or a second worker does not clear/inflate the
  counter. The API returns `429` + `Retry-After`, and the login page disables
  the form and shows a live countdown (persisted across a reload). A correct
  password is also refused during the lock.
- **IP brute-force layer**: 25 failed logins from one IP in 15 minutes →
  15-minute IP lock (`429` + `Retry-After`, shown as a countdown). Three such
  lockouts within 24 hours → 24-hour network block (`403`). IP failures are
  deliberately separate from the 3-attempt account lock so one employee's typos
  do not lock a shared office/NAT. A successful login does not reset the IP
  abuse counter. IPv6 addresses are keyed by /64, so privacy-address rotation
  inside one subscriber network does not reset the counter.
- **DB least privilege**: the Docker API connects as `insta_app`, a DML-only
  role with no table ownership/DDL. It has no `DELETE` or `TRUNCATE` on
  `login_attempts` / `ip_attempts`, so an API compromise or SQL-injection bug
  cannot wipe the lock rows. A separate one-shot `insta_migrator` role owns the
  schema and runs migrations/seeding; the API never receives its password.
- **Lock audit**: triggers on `login_attempts` / `ip_attempts` append every
  insert/update/delete to `security_audit` with the DB session actor. The API
  role has no direct access to that table, so it cannot rewrite history from a
  query bug. The table is in the same Postgres instance, so a DB admin can
  still tamper with it; ship/export it to an external append-only store if you
  need tamper evidence against DB-admin compromise.
- **Revocation**: `users.token_version` is bumped on password reset; every JWT
  minted before the reset is rejected by `current_user`.
- **Roles**: watchlist, monitor sessions, schedule and team management writes are
  super-admin only (schedule also allows managers); reads require a valid user.
- **Private media**: `/media/<file>` is no longer a public static mount. The API
  returns short-lived HMAC-signed URLs (`e` + `s`); bare, tampered, expired and
  path-traversal requests are rejected. This includes login screenshots. Only
  profile avatars are stored; post, reel and story covers are link-only and are
  never downloaded or kept on our disk.
- **Rate/size limits**: per-IP request and write limits, request-body cap, plus
  the stricter login/weblogin throttles. The Docker nginx frontend also caps
  `/api/auth/login` at 30 requests/minute per source (burst 15). The Docker
  deployment pins one API worker because the general limiter is process-local;
  the login lock is shared in Postgres. Behind Cloudflare, configure real-IP
  handling first or every visitor will look like the Cloudflare edge IP.
- **SSRF**: remote image/avatar fetches only allow public HTTPS hosts under
  `instagram.com`, `cdninstagram.com`, `fbcdn.net`, `facebook.com`. Every
  redirect hop is re-checked; loopback, private, link-local and metadata
  addresses are refused. Response size is capped and media is re-encoded.
- **Headers**: `nosniff`, `DENY` framing, no-referrer, Permissions-Policy, COOP,
  API CSP `default-src 'none'`, `no-store` on API responses. Production adds HSTS
  when the request is HTTPS; the Caddy edge also sends HSTS after terminating
  TLS. The Docker nginx frontend sets a restrictive CSP and security headers;
  the Cloudflare demo build ships the equivalent `_headers`.
- **Input validation**: usernames, monitor names, schedule times/gaps, passwords
  and query filters are validated server-side. Validation errors never echo the
  submitted value, so passwords cannot bounce back in a response or log.
- **Audit trail**: team, target, session, schedule and scraping start/stop actions
  write an `AppLog` line with actor, action, target and source IP. Passwords,
  cookies, tokens and session material are never logged.
- **At rest**: backend `.env` is 0600; `.sessions` and `.login-profiles` are 0700
  with 0600 files. Media files are 0600. Secrets and these directories are
  gitignored.
- **Frontend**: React escapes rendered text; scraped URLs pass through
  `safeHref()` so only `http(s)` can become a link.

## Production checklist

1. Set `APP_ENV=production`, `DEBUG=false`, and explicit `CORS_ORIGINS`.
2. Set `ALLOWED_HOSTS` to the real hostnames. Startup now refuses production
   with an empty host list, weak/short `JWT_SECRET`, `DEBUG=true`, or wildcard
   CORS.
3. Set `TRUST_PROXY=true` **only** behind a proxy you control. The Docker stack
   terminates TLS at Caddy, and nginx trusts `X-Forwarded-For` only from
   private Docker/LAN ranges before overwriting it with the resolved client
   address. If you add another proxy (Cloudflare), configure its real-IP
   handling first; see `ACCESS.md`.
4. Generate a long random `JWT_SECRET`; changing it invalidates all tokens and
   media links. Rotate it if it was ever exposed. Set `LOGIN_SECURITY_KEY` to a
   long random second password if you want the extra login step; treat it as a
   shared secret, not as MFA.
5. Rotate the Instagram/HF/DB credentials that have appeared in deploy files or
   URLs. Never commit `.env`, `.sessions`, `.login-profiles` or media.
6. Run a single API worker (the general rate limiter is in-process) or move that
   limiter to Redis before scaling out. The login lock is DB-backed already.
7. Back up Postgres before schema changes. Docker runs the schema/seed job as
   `insta_migrator`; the API runs with `AUTO_SCHEMA=false` as `insta_app`.
   Local development may keep `AUTO_SCHEMA=true`.
8. Keep `/docs` disabled in production (automatic when `APP_ENV=production`).
9. Use `docker compose` from `DOCKER.md`: only nginx is published; Postgres and
   the API stay on the private network, and the backend runs as non-root with
   `cap_drop: ALL`.
10. Review the Instagram automation against Instagram's Terms of Use and local
    law. This app automates a logged-in account and is inherently policy-risky.

## Known limitations

- Browser session cookies are protected by filesystem permissions, not encrypted
  at rest (no `cryptography` dependency installed). Full-disk encryption or a
  secrets manager is recommended for the host.
- JWTs live in `localStorage`. CSP, React escaping and `safeHref` reduce XSS
  impact, but a successful same-origin XSS could still read the token. A
  same-site HttpOnly cookie + CSRF token would be stronger; it is a larger change.
- General API rate limits are per process and in memory; restarting clears them
  and multiple workers do not share counters. The 3-attempt login lock is
  persistent in Postgres and shared across workers.
- The username lock is intentionally global, so an attacker who knows a
  username can keep that account locked for 60 seconds at a time (a small
  denial-of-service trade-off). A successful login clears the username counter.
- The 25-failure IP layer protects shared offices from single-user typos, but a
  sustained attack from the same NAT can still trigger the 15-minute/24-hour
  network lock for everyone behind it. Keep a manual admin escape hatch:
  `DELETE FROM ip_attempts WHERE ip = '<address>';` (run as the admin or
  migrator role; the API role cannot do this).
- This is rate limiting, not bot-proofing. The optional `LOGIN_SECURITY_KEY` is
  a shared second password, not MFA: it does not stop a stolen password plus a
  leaked key. There is no CAPTCHA/authenticator MFA, and a distributed botnet
  with many IPv4/IPv6 networks can still make attempts at the per-account
  ceiling. Strong unique passwords and HTTPS are still essential.
- `xlsx` has an unfixed upstream advisory. This app only writes exports and never
  parses uploaded spreadsheets, so the vulnerable read paths are not reachable.
- The app is single-tenant by design. Postgres RLS is not used; application-level
  roles separate staff capabilities. The API role cannot DELETE lock rows, but
  it can still UPDATE them as part of a login attempt (that is required for the
  lock to work). A DB admin or the migrator role can clear/modify them, and the
  lock-audit table is in the same database. Treat full DB/server access as a
  compromise and use an external access layer (Tailscale/Cloudflare Access) if
  that threat matters.
- Logs can contain signed media paths (not file contents). Keep log access
  restricted and rotate them.
