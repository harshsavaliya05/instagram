#!/usr/bin/env bash
echo "=== routers ==="
ls /home/harsh/insta-crm/backend/app/routers/
echo "=== all routes ==="
grep -rn "@router\.\(get\|post\)" /home/harsh/insta-crm/backend/app/routers/ | head -40
echo "=== check_one / check_target callers ==="
grep -rn "check_one\|check_target\|run_cycle" /home/harsh/insta-crm/backend/app/ | grep -v ".pyc" | head -20
