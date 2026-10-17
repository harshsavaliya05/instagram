#!/usr/bin/env bash
F=/home/harsh/insta-crm/backend/app/scraper/checker.py
S=$(grep -n "async def _page_fallback" "$F" | cut -d: -f1)
E=$(grep -n "^async def \|^def " "$F" | awk -F: -v s="$S" '$1 > s {print $1; exit}')
echo "fallback lines: $S .. $E"
awk -v s="$S" -v e="$E" 'NR>=s && NR<=e && (/return None/ || /raise /)' "$F" | head
echo "--- numbered returns ---"
awk -v s="$S" -v e="$E" 'NR>=s && NR<=e && /return None/ {print NR": "$0}' "$F"
echo "--- tail of function ---"
sed -n "$((E-25)),$((E-1))p" "$F"
