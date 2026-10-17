"""Swap the inline dialog JS chunk for the shared module-level constant."""
import io

P = "/home/harsh/insta-crm/backend/app/scraper/checker.py"
src = io.open(P, encoding="utf-8").read().replace("\r\n", "\n")
lines = src.split("\n")

start = None
for i, ln in enumerate(lines):
    if ln.strip().startswith('_CHUNK = """async (args) => {'):
        start = i
        break
if start is None:
    raise SystemExit("start marker not found")

end = None
for j in range(start + 1, len(lines)):
    if lines[j].rstrip() == '                }"""':
        end = j
        break
if end is None:
    raise SystemExit("end marker not found")

indent = " " * (len(lines[start]) - len(lines[start].lstrip()))
lines[start:end + 1] = [f"{indent}_CHUNK = _DLG_SCROLL_JS"]
io.open(P, "w", encoding="utf-8", newline="\n").write("\n".join(lines))
print(f"replaced lines {start + 1}..{end + 1} with a single assignment")
