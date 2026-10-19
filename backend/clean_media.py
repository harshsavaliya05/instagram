"""Delete bundled media files that no demo row references (storage saving).

Run export_demo_data.py first: it copies every referenced cover into
public/media. Anything left unreferenced here is genuinely unused, so it goes
— including old login screenshots, which the backend recreates on demand and
which therefore never belong in a static bundle.
"""
import glob
import json
import os

MEDIA = "/home/harsh/insta-crm/frontend/public/media"
DEMO = "/home/harsh/insta-crm/frontend/public/demo_data"

used = set()
for name in os.listdir(DEMO):
    if not name.endswith(".json"):
        continue
    data = json.load(open(os.path.join(DEMO, name), encoding="utf-8"))
    rows = data if isinstance(data, list) else []
    for r in rows:
        if not isinstance(r, dict):
            continue
        for key, val in r.items():
            if isinstance(val, str) and val.startswith("/media/"):
                used.add(os.path.basename(val))
            elif isinstance(val, str) and val.startswith("http") and "/media/" in val:
                used.add(os.path.basename(val.split("/media/")[-1]))

deleted = 0
freed = 0
for path in glob.glob(os.path.join(MEDIA, "*")):
    b = os.path.basename(path)
    if b in used:
        continue
    freed += os.path.getsize(path)
    os.remove(path)
    deleted += 1

print("deleted:", deleted, "files")
print("freed MB:", round(freed / 1048576, 2))
print("files left:", len(glob.glob(os.path.join(MEDIA, "*"))))
