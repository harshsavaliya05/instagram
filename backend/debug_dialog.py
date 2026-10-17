"""Debug the following-dialog collection: how many anchors exist, what the
suggested-filter drops, and whether the dialog survives a scroll round."""
import asyncio

from app.scraper.pool import acquire, release

URL = "https://www.instagram.com/diamond.dealer/"

INSPECT = """() => {
    const dlg = document.querySelector('div[role="dialog"]');
    if (!dlg) return {dialog: false};
    const anchors = Array.from(dlg.querySelectorAll('a')).filter(a => a.href &&
        a.href.startsWith('https://www.instagram.com/') &&
        !a.href.includes('/explore/') && !a.href.includes('#'));
    const users = anchors.map(a => a.href.replace('https://www.instagram.com/', '').replace(/\\//g, ''))
        .filter(u => u && !u.includes('?') && !u.includes('stories') && !u.includes('direct'));
    const texts = Array.from(dlg.querySelectorAll('*')).map(el => (el.innerText || '').trim())
        .filter(t => t === 'Suggested for you' || t === 'Suggestions for you' || t === 'Suggested');
    let scrollable = null;
    for (const d of Array.from(dlg.querySelectorAll('*'))) {
        const st = window.getComputedStyle(d);
        if ((st.overflowY === 'auto' || st.overflowY === 'scroll') && d.scrollHeight > d.clientHeight + 20) {
            scrollable = d; break;
        }
    }
    return {
        dialog: true,
        anchors: anchors.length,
        users: users.length,
        first: users.slice(0, 6),
        suggestedMarkers: texts.length,
        markerText: texts.slice(0, 2),
        scrollable: !!scrollable,
        scrollH: scrollable ? scrollable.scrollHeight : 0,
        clientH: scrollable ? scrollable.clientHeight : 0,
        scrollTop: scrollable ? Math.round(scrollable.scrollTop) : 0,
    };
}"""

SCROLL = """(rounds) => {
    const dlg = document.querySelector('div[role="dialog"]');
    if (!dlg) return {ok: false};
    let sc = null;
    for (const d of Array.from(dlg.querySelectorAll('*'))) {
        const st = window.getComputedStyle(d);
        if ((st.overflowY === 'auto' || st.overflowY === 'scroll') && d.scrollHeight > d.clientHeight + 20) {
            sc = d; break;
        }
    }
    if (!sc) return {ok: true, sc: false, h: 0};
    const out = [];
    for (let i = 0; i < rounds; i++) {
        sc.scrollTop = sc.scrollHeight * (0.55 + 0.4 * Math.random());
        sc.dispatchEvent(new Event('scroll', {bubbles: true}));
        out.push([sc.scrollTop, sc.scrollHeight]);
    }
    return {ok: true, sc: true, h: sc.scrollHeight, steps: out};
}"""


async def main() -> None:
    ctx = await acquire("Monitor 01")
    page = await ctx.new_page()
    try:
        await page.goto(URL, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(6)
        clicked = await page.evaluate("""() => {
            const top = (a) => { const r = a.getBoundingClientRect(); return r.top >= 0 && r.top < 460 && r.width > 0; };
            let f = Array.from(document.querySelectorAll('header a[href*="/following"]')).find(top);
            if (!f) f = Array.from(document.querySelectorAll('header a, header button'))
                .find(a => (a.innerText || '').toLowerCase().includes('following') && top(a));
            if (f) { f.click(); return true; }
            return false;
        }""")
        print("clicked:", clicked)
        try:
            await page.wait_for_selector('div[role="dialog"]', timeout=15000)
            print("dialog appeared")
        except Exception as exc:
            print("no dialog:", type(exc).__name__)
            return
        await asyncio.sleep(4)
        print("inspect:", await page.evaluate(INSPECT))
        for i in range(4):
            res = await page.evaluate(SCROLL, 3)
            await asyncio.sleep(4)
            ins = await page.evaluate(INSPECT)
            print(f"round {i + 1}: scroll={res} -> users={ins.get('users')} "
                  f"scrollTop={ins.get('scrollTop')}/{ins.get('scrollH')} dialog={ins.get('dialog')}")
    finally:
        try:
            await page.close()
        except Exception:
            pass
        await release("Monitor 01")


asyncio.run(main())
