import asyncio
from app.scraper.pool import acquire, release
from app.db import SessionLocal
from app.models import Target

async def pic_of(ctx, u):
    page = await ctx.new_page()
    try:
        await page.goto(f"https://www.instagram.com/{u}/", wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(5000)
        return await page.evaluate("() => (document.querySelector('meta[property=\"og:image\"]') || {}).content || ''")
    finally:
        try: await page.close()
        except Exception: pass

async def m():
    db = SessionLocal()
    names = [t.username for t in db.query(Target).all()]
    db.close()
    print("TARGETS:", names)
    ctx = await acquire("Monitor 02")
    try:
        for u in names:
            try:
                pic = await pic_of(ctx, u)
                print(u, "pic_len=", len(pic or ""))
                if pic:
                    db2 = SessionLocal()
                    try:
                        t = db2.query(Target).filter_by(username=u).first()
                        if t:
                            t.avatar_url = pic[:1000]
                            db2.commit()
                    finally:
                        db2.close()
            except Exception as e:
                print(u, "FAIL", type(e).__name__)
            await asyncio.sleep(6)
    finally:
        await release("Monitor 02")

asyncio.run(m())
