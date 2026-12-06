# -*- coding: utf-8 -*-
"""列出某栏目页上所有含关键词的链接。用法: python _s4_links.py <url> [kw]"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _s4_probe import decode, fetch  # noqa: E402

url = sys.argv[1]
kw = sys.argv[2] if len(sys.argv) > 2 else "通报"
raw, st = fetch(url)
t = decode(raw)
print(st, len(t))
for m in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', t, re.S | re.I):
    txt = re.sub(r"<[^>]+>", "", m.group(2)).strip()
    if kw in txt:
        print(m.group(1), "|", txt[:70])
