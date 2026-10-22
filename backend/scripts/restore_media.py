"""Re-download the detection covers I pruned by mistake, from the CDN URL that
media_items still holds (matched by media_pk = filename without extension)."""
import re
from io import BytesIO

import urllib.request

from app.db import SessionLocal
from app.models import MediaItem
from app.scraper.media_store import MEDIA_DIR

MISSING = [
    "code_Del37cFH0YW.webp", "code_Del_KztDJWo.webp", "code_DejeqZ6EVvy.webp",
    "code_Deje0yVkUAV.webp", "code_Dele_8fRdZ4.webp", "code_DelbtgGR9mP.webp",
    "code_DejiZ_sO8da.webp", "code_DejlPOytzDb.webp", "code_DelyfMgjDFK.webp",
    "code_DelyFDkRc83.jpg", "code_Delp4r_xLjO.webp", "code_DelyoMQDCmm.webp",
    "code_DelNMaqsMGh.webp", "code_Del_UvuDBGI.webp", "code_DemAdufRDjR.jpg",
    "code_Del7_QmR8Ic.jpg",
]
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0 Safari/537.36"

db = SessionLocal()
rows = {r.media_pk: r.image_url for r in db.query(MediaItem).all()}
db.close()

ok, nodata, fail = [], [], []
for name in MISSING:
    pk = re.sub(r"\.(webp|jpg|jpeg|png)$", "", name)
    url = rows.get(pk)
    if not url or not url.startswith("http"):
        nodata.append(name)
        continue
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        body = urllib.request.urlopen(req, timeout=25).read()
        # keep the extension honest: re-encode whatever came back as webp
        try:
            from PIL import Image

            img = Image.open(BytesIO(body))
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGB")
            buf = BytesIO()
            img.save(buf, "WEBP", quality=80, method=6)
            out, target = buf.getvalue(), pk + ".webp"
        except Exception:
            out, target = body, name
        (MEDIA_DIR / target).write_bytes(out)
        ok.append(target)
    except Exception as e:
        fail.append(f"{name}: {type(e).__name__}")

print("restored from CDN:", len(ok))
for n in ok:
    print("   ", n)
print("no media_items row left:", len(nodata))
for n in nodata:
    print("   ", n)
print("download failed:", len(fail))
for n in fail:
    print("   ", n)
