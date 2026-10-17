#!/usr/bin/env bash
# Watch the live per-monitor phase + digits for a while (server side truth).
for _ in 1 2 3 4 5 6 7 8 9 10; do
  bash /home/harsh/insta-crm/backend/check_rest.sh | tr '\n' ' '
  echo
  sleep 22
done
echo "=== API LOG (last 8) ==="
tail -8 /tmp/ig_api.log 2>/dev/null || echo "(no API responses logged)"
