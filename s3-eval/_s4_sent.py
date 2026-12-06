# -*- coding: utf-8 -*-
"""给定 url + 锚点，打印包含锚点的「分句」原文（用于人工核对逐字文本）。"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _s4_probe import fetch  # noqa: E402
from _s4_text import to_text  # noqa: E402

CASES = json.loads(Path(sys.argv[1]).read_text("utf-8"))
texts = {}
out = []
for c in CASES:
    u = c["url"]
    if u not in texts:
        raw, _st = fetch(u)
        texts[u] = to_text(raw)
    t = texts[u]
    i = t.find(c["anchor"])
    if i < 0:
        out.append({"anchor": c["anchor"], "found": False})
        continue
    # 取包含锚点的分句（以 。；\n 为界）
    s = max(t.rfind(ch, 0, i) for ch in "。；\n") + 1
    e_candidates = [j for j in (t.find(ch, i) for ch in "。；\n") if j != -1]
    e = min(e_candidates) + 1 if e_candidates else len(t)
    sent = t[s:e].strip()
    out.append({"anchor": c["anchor"], "url": u, "sent": sent, "found": True})
Path("_cache/s4/_sent_dump.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
for o in out:
    print(("-" * 70))
    print("ANCHOR:", o["anchor"], "" if o.get("found") else "  [NOT FOUND]")
    if o.get("found"):
        print("SENT  :", o["sent"])
