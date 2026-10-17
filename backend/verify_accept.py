"""Acceptance-rule check: 95% first baseline, 98% diff, <=2 shortfall always ok."""
from app.scraper.checker import _baseline_acceptable as a

cases = [
    ("1970/2010 first", a(1970, 2010), True),
    ("1970/2010 diff", a(1970, 2010, diff=True), True),
    ("1892/2010 first (94%)", a(1892, 2010), False),
    ("1909/2010 first (94.98%)", a(1909, 2010), False),
    ("1910/2010 first (95.02%)", a(1910, 2010), True),
    ("1903/2004 first (94.9%)", a(1903, 2004), False),
    ("1904/2004 first (95%)", a(1904, 2004), True),
    ("4/6 small (shortfall 2)", a(4, 6), True),
    ("3/6 small (shortfall 3)", a(3, 6), False),
    ("5/6 small", a(5, 6), True),
    ("2003/2004 shortfall 1", a(2003, 2004), True),
]
bad = 0
for label, got, want in cases:
    ok = "ok " if got == want else "MISMATCH"
    if got != want:
        bad += 1
    print(f"{ok} {label}: {got} (want {want})")
print("all good" if not bad else f"{bad} mismatches")
