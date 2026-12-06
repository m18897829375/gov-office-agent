# -*- coding: utf-8 -*-
"""附加校验：金标是否能在**原始 HTML**（未做标签清洗）里直接逐字命中。"""
import json
import sys
import time
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
DIR = Path(__file__).resolve().parent
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124.0 Safari/537.36"}
rows = [json.loads(ln) for ln in (DIR / "s4-eval-set-v1.jsonl").read_text("utf-8").splitlines() if ln.strip()]
raws = {}
for u in {r["provenance"]["url"] for r in rows}:
    with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=45) as resp:
        raws[u] = resp.read().decode("utf-8", "ignore")
    time.sleep(0.6)
raw_hit = 0
for r in rows:
    h = raws[r["provenance"]["url"]]
    e = r["expected"]
    keys = ("gold_answer", "gold_correct", "gold_wrong")
    miss = [k for k in keys if h.find(e[k]) < 0]
    inp = h.find(r["input"]["documents"][0]["text"]) >= 0
    if not miss and inp:
        raw_hit += 1
    else:
        print(f"  [MISS] {r['id']} input_raw={inp} gold_raw_miss={miss}")
print(f"原始 HTML 直接命中：{raw_hit}/{len(rows)} = {raw_hit / len(rows) * 100:.1f}%")
