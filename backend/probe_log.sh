#!/usr/bin/env bash
cd /home/harsh/insta-crm/backend
echo "=== log tables ==="
grep -n "__tablename__" app/models.py | head -20
echo
echo "=== 429 / rate-limit / incomplete / auto-scrape counts in current log ==="
grep -a -o -E "429|rate limited|rate-limited|Following list incomplete|Auto page scrape|backoff" /tmp/uv.log \
  | sort | uniq -c | sort -rn | head -12
echo
echo "=== last 12 scraper-ish log lines ==="
grep -a -v -E "GET /auth/me|GET /users|GET /schedule/status|GET /logs" /tmp/uv.log | tail -12
