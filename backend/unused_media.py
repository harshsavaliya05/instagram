"""Which bundled media files are actually referenced by the demo data?"""
import glob
import json
import os

MEDIA = "/home/harsh/insta-crm/frontend/public/media"
DEMO = "/home/harsh/insta-crm/frontend/public/demo_data"

used = set()
for name in ("targets.json", "detections.json", "media_items.json"):
    p = os.path.join(DEMO, name)
    if not os.path.exists(p):
        continue
    data = json.load(open(p))
    rows = data if isinstance(data, list) else []
    for r in rows:
        for key in ("avatar_url", "media_url", "image_url", "local_path", "old_text", "new_text"):
            v = str(r.get(key) or "")
            if v.startswith("/media/"):
                used.add(os.path.basename(v))

files = [os.path.basename(f) for f in glob.glob(os.path.join(MEDIA, "*"))]
unused = sorted(set(files) - used)
print("files:", len(files), "referenced:", len([f for f in files if f in used]),
      "unreferenced:", len(unused))
for f in unused:
    print("   unused:", f, round(os.path.getsize(os.path.join(MEDIA, f)) / 1024, 1), "KB")
