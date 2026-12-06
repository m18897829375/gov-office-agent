# -*- coding: utf-8 -*-
"""定位原始 HTML 中某片段附近的标记，解释 raw-hit 未命中的原因。"""
import re
import sys
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124.0 Safari/537.36"}
url, needle = sys.argv[1], sys.argv[2]
with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=45) as r:
    h = r.read().decode("utf-8", "ignore")
for m in re.finditer(r"[^>]{0,40}" + re.escape(needle[:6]), h):
    seg = h[max(0, m.start() - 120): m.start() + 300]
    print("=" * 70)
    print(seg)
    break
print("\n--- 计数 ---", h.count(needle[:6]))
