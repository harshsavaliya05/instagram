"""Zip the freshly built demo frontend for the Cloudflare Pages upload."""
import os
import zipfile

SRC = "/home/harsh/insta-crm/frontend/dist"
OUT = "/mnt/c/Users/Dell/insta-crm-dist.zip"

if os.path.exists(OUT):
    os.remove(OUT)
n = 0
with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
    for root, _dirs, files in os.walk(SRC):
        for f in files:
            p = os.path.join(root, f)
            z.write(p, os.path.relpath(p, SRC))
            n += 1
print("zipped files:", n)
print("size MB:", round(os.path.getsize(OUT) / 1048576, 2))
with zipfile.ZipFile(OUT) as z:
    names = z.namelist()
    print("index.html at root:", "index.html" in names)
    print("demo json:", [x for x in names if "demo_data" in x][:4])
    print("media count:", len([x for x in names if x.startswith("media/")]))
