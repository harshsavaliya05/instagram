#!/usr/bin/env bash
set -euo pipefail

echo "==> Checking cloudflared…"
if command -v cloudflared >/dev/null 2>&1; then
  cloudflared version
else
  echo "==> Installing cloudflared…"
  cd /tmp
  curl -L --output cloudflared.deb https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb
  sudo dpkg -i cloudflared.deb
  cloudflared version
fi

echo "==> Checking backend on :8000…"
curl -s --max-time 5 http://127.0.0.1:8000/health || {
  echo "Backend not running on :8000! Start it first."
  exit 1
}
echo "Backend is up."

echo "==> Starting Cloudflare Tunnel on :8000…"
nohup cloudflared tunnel --url http://localhost:8000 > /tmp/cf-tunnel.log 2>&1 &
TUNNEL_PID=$!
echo "Tunnel PID: $TUNNEL_PID"

echo "==> Waiting for public URL…"
for i in $(seq 1 30); do
  URL=$(grep -oE 'https://[a-zA-Z0-9-]+\.trycloudflare\.com' /tmp/cf-tunnel.log | head -1)
  if [[ -n "$URL" ]]; then
    echo "Tunnel URL: $URL"
    echo "$URL" > /tmp/cf-tunnel-url.txt
    break
  fi
  sleep 2
done

if [[ -z "$URL" ]]; then
  echo "Could not get tunnel URL. Check /tmp/cf-tunnel.log"
  cat /tmp/cf-tunnel.log
  exit 1
fi

echo "==> Done. Tunnel running in background (PID $TUNNEL_PID)."
