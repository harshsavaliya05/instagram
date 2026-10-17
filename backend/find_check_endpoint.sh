#!/usr/bin/env bash
grep -rn "check" /home/harsh/insta-crm/backend/app/routers/*.py | grep -i "post\|@router" | head -30
echo "=== frontend phase labels ==="
grep -n "page scroll\|following list\|cop" /home/harsh/insta-crm/frontend/src/pages/Cycle.tsx | head
