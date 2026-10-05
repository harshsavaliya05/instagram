"""Manual session import - bypass when the server IP is flagged.

Log the ID in from a trusted browser (your Windows Chrome / phone),
copy 3 cookies from there and paste them here. No server-side login,
so no recaptcha either.

Usage (from backend/):
    .venv/bin/python -m app.scraper.import_session --monitor "Monitor 02" --sessionid "PASTE" --csrftoken "PASTE" --ds_user_id "PASTE"
"""
import argparse
import json
import time

from .browser import lock_down, session_file


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--monitor", required=True)
    ap.add_argument("--sessionid", required=True)
    ap.add_argument("--csrftoken", required=True)
    ap.add_argument("--ds_user_id", required=True)
    args = ap.parse_args()

    now = time.time()
    year = 86400 * 365
    cookies = [
        {"name": "sessionid", "value": args.sessionid, "domain": ".instagram.com", "path": "/",
         "expires": now + year, "httpOnly": True, "secure": True, "sameSite": "None"},
        {"name": "csrftoken", "value": args.csrftoken, "domain": ".instagram.com", "path": "/",
         "expires": now + year, "httpOnly": False, "secure": True, "sameSite": "Lax"},
        {"name": "ds_user_id", "value": args.ds_user_id, "domain": ".instagram.com", "path": "/",
         "expires": now + year, "httpOnly": False, "secure": True, "sameSite": "None"},
        {"name": "rur", "value": "HIL", "domain": ".instagram.com", "path": "/",
         "expires": -1, "httpOnly": True, "secure": True, "sameSite": "Lax"},
        {"name": "mid", "value": "imported", "domain": ".instagram.com", "path": "/",
         "expires": now + year, "httpOnly": True, "secure": True, "sameSite": "None"},
        {"name": "ig_did", "value": "imported", "domain": ".instagram.com", "path": "/",
         "expires": now + year, "httpOnly": True, "secure": True, "sameSite": "None"},
    ]
    data = {"cookies": cookies, "origins": [{"origin": "https://www.instagram.com", "localStorage": []}]}
    dest = session_file(args.monitor)
    dest.write_text(json.dumps(data))
    lock_down(dest)
    print(f"Session imported: {dest} (owner-only)")


if __name__ == "__main__":
    main()
