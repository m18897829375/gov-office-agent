# -*- coding: utf-8 -*-
"""打印每页的标题候选与日期候选，便于填写 provenance。"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _s4_probe import fetch  # noqa: E402
from _s4_text import to_text  # noqa: E402

URLS = [ln.strip() for ln in Path("_s4_urls_all.txt").read_text("utf-8").splitlines() if ln.strip()]
for u in URLS:
    raw, st = fetch(u)
    t = to_text(raw)
    dates = re.findall(r"(20\d{2})[年\-/\.](\d{1,2})[月\-/\.](\d{1,2})日?", t)[:6]
    print("=" * 80)
    print(u, st)
    for ln in t.splitlines()[:8]:
        if len(ln) > 8 and "通报" in ln:
            print("  TITLE:", ln[:90])
            break
    print("  DATES:", ["-".join(f"{a}-{int(b):02d}-{int(c):02d}" for a, b, c in [d]) for d in dates])
