"""Delete bundled media files that no demo row references (storage saving).

Keeps the current login screenshots (wl_Monitor_01*) — the login UI fetches
those by name, so they are not judged by the JSON scan.
"""
import glob
import json
import os

MEDIA = "/home/harsh/insta-crm/frontend/public/media"
DEMO = "/home/harsh/insta-crm/frontend/public/demo_data"
KEEP = ("wl_Monitor_01",)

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
kept_orphan = []
for path in glob.glob(os.path.join(MEDIA, "*")):
    b = os.path.basename(path)
    if b in used:
        continue
    if b.startswith(KEEP):
        kept_orphan.append(b)
        continue
    freed += os.path.getsize(path)
    os.remove(path)
    deleted += 1

print("deleted:", deleted, "files")
print("freed MB:", round(freed / 1048576, 2))
print("kept orphan login shots:", kept_orphan)
print("files left:", len(glob.glob(os.path.join(MEDIA, "*"))))
