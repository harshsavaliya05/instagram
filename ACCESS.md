# Putting the app behind an access layer

The app's login lock stops password guessing, but it cannot stop someone who
already has DB/server access. For a real deployment, make the app unreachable
unless the request has already passed an identity-aware gate.

## Best for an internal team: Tailscale

Use this when only employees need access.

1. Install Tailscale on the Docker host and join it to the tailnet.
2. Bind Caddy only to the Tailscale interface, not the public interface. For
   example, publish `100.x.y.z:443:443` and `100.x.y.z:80:80` (the host's
   Tailscale IP), or use a host firewall to allow `80`/`443` only from
   `tailscale0`. The frontend's `127.0.0.1:8080` debugging port is already
   host-local and is not reachable over the tailnet.
3. Remove any public DNS record / port-forward for the app.
4. Give each employee their own Tailscale identity; use device approval and
   ACLs so only the right people can reach the host.

Result: an attacker on the public internet cannot reach the login page at all.
Tailscale does not replace the app's password, but it removes the public brute
force surface and gives you device-level identity.

## Best for clients / a public URL: Cloudflare Access

Use this when people outside your network need a normal HTTPS URL.

1. Put the hostname behind Cloudflare (proxied DNS).
2. In **Zero Trust → Access → Applications**, create a self-hosted app for the
   hostname. Add an `Allow` policy for specific emails/groups. Configure an
   identity provider with MFA.
3. Add a WAF rate-limit rule for `/api/auth/login` (for example, 20 requests
   per minute per IP, then block/challenge) and enable Turnstile on the login
   page if bots are a problem.
4. Do **not** publish Postgres or the API. Restrict the origin firewall to
   Cloudflare, or use a Cloudflare Tunnel so there is no inbound web port.
5. Keep the app's own login as a second layer. Edge identity does not make
   weak app passwords safe.

Important: with a Cloudflare proxy/tunnel, Caddy sees the Cloudflare
edge/cloudflared address rather than the visitor's IP. The app's IP lock then
treats all visitors as one network. Either:

- keep the app internal-only (Tailscale) and avoid this problem, or
- **only after** the origin firewall accepts traffic solely from Cloudflare,
  add Cloudflare's current ranges to Caddy's `trusted_proxies` and set
  `client_ip_headers CF-Connecting-IP X-Forwarded-For` in a global options
  block, then verify `client_ip` in the logs is the visitor IP. Caddy then
  passes the real IP to nginx, which already trusts private-range proxies and
  forwards it to the API.

Do not trust `CF-Connecting-IP` or `X-Forwarded-For` on a directly reachable
origin; a client can forge it. nginx's `real_ip` trust is deliberately limited
to private Docker/LAN ranges for this reason.

## What this does and does not fix

- Fixes: public brute force, unauthenticated access, stolen-password-only
  access (with MFA), and lock-row deletion by someone who only has DB/app
  access but not the edge identity.
- Does not fix: a compromised Cloudflare/Tailscale account, a host root
  compromise, or a malicious insider with valid MFA. Those need account
  recovery, host hardening, audit export and incident response.

## Recommended order

1. Tailscale/Cloudflare Access + MFA.
2. DB least privilege (already in the Docker stack: `insta_app` vs
   `insta_migrator`).
3. Export `security_audit` to an external append-only log store and alert on
   lock-row deletes / privilege changes / login spikes.
4. Docker host hardening, secret rotation, backups.
