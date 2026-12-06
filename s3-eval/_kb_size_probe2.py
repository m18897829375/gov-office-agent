import re, html, hashlib
from pathlib import Path

root = Path("_cache")
files = [p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in (".html", ".htm", ".txt")]

def text_of(p):
    try:
        s = p.read_bytes().decode("utf-8", "ignore")
    except Exception:
        return ""
    s = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"\s+", " ", s).strip()
    return s

total = 0
hashes = set()
lens = []
for p in files:
    t = text_of(p)
    if not t:
        continue
    total += len(t)
    lens.append(len(t))
    hashes.add(hashlib.sha1(t.encode("utf-8", "ignore")).hexdigest())

lens.sort()
n = len(lens)
print("docs with text:", n, "of", len(files))
print("unique (by text hash):", len(hashes))
print("total chars: %.2f M" % (total / 1e6))
print("median chars:", lens[n // 2], " p90:", lens[int(n * 0.9)], " max:", lens[-1])

for cs in (400, 600, 800):
    est = int(total / cs * 1.15)
    print("chunks @ %d chars (+15%% overlap): %d  (=%.0fk)" % (cs, est, est / 1000))
