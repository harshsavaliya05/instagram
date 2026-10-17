"""What exactly are the 53 files in frontend/public/media?"""
import glob
import json
import os
import re

MEDIA = "/home/harsh/insta-crm/frontend/public/media"
DEMO = "/home/harsh/insta-crm/frontend/public/demo_data"

files = sorted(glob.glob(os.path.join(MEDIA, "*")))
print("total files:", len(files))
print("total size MB:", round(sum(os.path.getsize(f) for f in files) / 1048576, 2))
prefixes = {}
for f in files:
    b = os.path.basename(f)
    pre = b.split("_")[0]
    prefixes[pre] = prefixes.get(pre, 0) + 1
print("name prefixes:", prefixes)
print("sample names:", [os.path.basename(f) for f in files[:8]])

# who references them
refs = {"avatar": set(), "media": set()}
tmap = {}
tj = os.path.join(DEMO, "targets.json")
if os.path.exists(tj):
    data = json.load(open(tj))
    rows = data if isinstance(data, list) else data.get("items") or data.get("targets") or []
    for r in rows:
        tmap[r.get("id")] = r.get("username")
        au = str(r.get("avatar_url") or "")
        if au.startswith("/media/"):
            refs["avatar"].add(os.path.basename(au))

dj = os.path.join(DEMO, "detections.json")
if os.path.exists(dj):
    data = json.load(open(dj))
    rows = data if isinstance(data, list) else data.get("items") or []
    for r in rows:
        mu = str(r.get("media_url") or "")
        if mu.startswith("/media/"):
            refs["media"].add(os.path.basename(mu))

print("avatars referenced by targets:", len(refs["avatar"]))
print("post/reel images referenced by detections:", len(refs["media"]))
print("targets in demo:", list(tmap.values()))
