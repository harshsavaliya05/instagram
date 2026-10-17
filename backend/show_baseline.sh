#!/usr/bin/env bash
F=/home/harsh/insta-crm/backend/app/scraper/checker.py
grep -n "_baseline_acceptable" "$F"
echo "=== def ==="
L=$(grep -n "def _baseline_acceptable" "$F" | cut -d: -f1)
sed -n "${L},$((L+16))p" "$F"
echo "=== usages in api path ==="
grep -n "acceptable\|_follow_list_ok\|incomplete" "$F" | head -20
