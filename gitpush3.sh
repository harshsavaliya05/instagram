#!/bin/bash
cd ~/insta-crm
git add backend/app/scraper/weblogin.py backend/app/schemas.py backend/app/routers/sessions.py frontend/src/pages/Dummies.tsx
git commit -qm 'Challenge options in website login'
git log --oneline | head -2
git push origin master 2>&1 | tail -2
