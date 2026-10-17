#!/usr/bin/env bash
echo "=== gap defaults (target ke beech ka time) ==="
grep -rn "gap_min\|gap_max" /home/harsh/insta-crm/backend/app --include=*.py | grep -v "fit_gap" | head -12
echo
echo "=== har andar ke pause ki range (random) ==="
grep -rn "_pause(\"\|_pause('" /home/harsh/insta-crm/backend/app/scraper/checker.py | head -16
echo
echo "=== scroll + mouse randomness ==="
grep -rn "roll_fracs\|roll_blocks\|uniform(" /home/harsh/insta-crm/backend/app/scraper/checker.py | head -14
