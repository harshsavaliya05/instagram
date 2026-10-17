#!/usr/bin/env bash
# Latest activity/log entries from the running scraper.
BASE=http://127.0.0.1:8000
TOKEN=$(curl -s -X POST "$BASE/auth/login" -H 'Content-Type: application/json' \
  -d '{"username":"harsh","password":"REMOVED-SECRET"}' \
  | python3 -c 'import json,sys;print(json.load(sys.stdin).get("access_token",""))')
echo "== last 12 log lines =="
curl -s "$BASE/logs?limit=12" -H "Authorization: Bearer $TOKEN" -o /tmp/logs_raw.json
head -c 200 /tmp/logs_raw.json; echo
python3 - << 'EOF'
import json
rows = json.load(open("/tmp/logs_raw.json"))
print("fields:", list(rows[0].keys()) if isinstance(rows, list) and rows else "none")
for r in (rows if isinstance(rows, list) else [])[:12]:
    print({k: str(v)[:90] for k, v in r.items()})
EOF
echo "== current cycle =="
curl -s "$BASE/schedule/status" -H "Authorization: Bearer $TOKEN" | python3 -c "
import json,sys
s=json.load(sys.stdin)
print('cycle_active:', s['cycle_active'], '| doing:', s['cycle'].get('current_monitor'), '->', s['cycle'].get('current_target'))
print('done:', s['cycle'].get('done'), '| total:', s['cycle'].get('total'))
print('last_result:', s.get('last_result'))
"
