#!/usr/bin/env bash
F=/home/harsh/insta-crm/backend/app/scraper/checker.py
grep -n "if not body" "$F"
grep -n "if not (m_posts or m_fol)" "$F"
grep -n "body = await page.evaluate" "$F"
grep -n "page-load" "$F"
