---
title: insta-crm API
emoji: 📡
colorFrom: red
colorTo: gray
sdk: docker
app_port: 7860
pinned: false
---

# insta-crm backend (FastAPI + Playwright scraper)

Runs the FastAPI CRM API on port 7860 (HF default). Chromium + Xvfb are
installed so the scraper behaves exactly like the local deployment:
headful website logins under a virtual display, random human cadence.

Config comes from Space secrets: `DB_URL` (Neon), `JWT_SECRET`,
`CORS_ORIGINS` (the Cloudflare Pages URL). Data lives in Neon, so Space
restarts never lose records — only session files need a re-login from the
admin Sessions page.
