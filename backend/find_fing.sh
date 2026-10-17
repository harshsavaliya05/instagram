#!/usr/bin/env bash
F=/home/harsh/insta-crm/backend/app/scraper/checker.py
grep -n "following" "$F" | sed -n '1,10p'
echo "--- around the fetch_following call sites ---"
grep -n "live = await fetch_following" "$F"
