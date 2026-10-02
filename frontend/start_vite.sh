#!/bin/bash
cd ~/insta-crm/frontend
setsid nohup node node_modules/.bin/vite --port 3000 --host > /tmp/vite.log 2>&1 < /dev/null &
echo "vite pid: $!"
sleep 8
tail -6 /tmp/vite.log
curl -s -o /dev/null -w "local3000:%{http_code}\n" --max-time 10 http://127.0.0.1:3000/