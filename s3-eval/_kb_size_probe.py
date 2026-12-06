import os, re, html, random
from pathlib import Path

root = Path("_cache")
files = [p for p in root.rglob("*") if p.is_file()]
ext = {}
for p in files:
    ext[p.suffix.lower()] = ext.get(p.suffix.lower(), 0) + 1
print("files", len(files), "ext", ext)
tot = sum(p.stat().st_size for p in files)
print("raw bytes %.1f MB" % (tot / 1e6))

def text_of(p):
    try:
        b = p.read_bytes()[:400000]
        s = b.decode("utf-8", "ignore")
    except Exception:
        return ""
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"\s+", " ", s)
    return s

cand = [p for p in files if p.suffix.lower() in (".html", ".htm", ".txt")]
if not cand:
    cand = files
random.seed(0)
sample = random.sample(cand, min(60, len(cand)))
ratios, chars = [], []
for p in sample:
    t = text_of(p)
    if t:
        ratios.append(len(t) / max(1, p.stat().st_size))
        chars.append(len(t))
if chars:
    ratios.sort(); chars.sort()
    print("sample n", len(sample), "median ratio %.3f" % ratios[len(ratios) // 2],
          "median chars", chars[len(chars) // 2])
    print("est text chars total %.2f M" % (sum(chars) / len(chars) * len(files) / 1e6))
