# -*- coding: utf-8 -*-
"""逐字段比对 raw HTML 命中情况，打印失败处的前后 80 字上下文（定位实体/标签干扰）。"""
import json
import sys
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124.0 Safari/537.36"}
DIR = "C:/Users/ASUS/Desktop/agent开发项目/s3-eval/"
rows = [json.loads(x) for x in open(DIR + "s4-eval-set-v1.jsonl", encoding="utf-8") if x.strip()]
target = sys.argv[1]
r = next(x for x in rows if x["id"] == target)
with urllib.request.urlopen(urllib.request.Request(r["provenance"]["url"], headers=UA), timeout=45) as resp:
    h = resp.read().decode("utf-8", "ignore")
for k in ("gold_answer", "gold_correct", "gold_wrong"):
    v = r["expected"][k]
    i = h.find(v)
    print(f"[{k}] hit={i>=0} len={len(v)}")
    if i < 0:
        head = v[:6]
        j = h.find(head)
        print("   首6字位置:", j)
        if j >= 0:
            print("   raw:", repr(h[j:j + len(v) + 40]))
            print("   gold:", repr(v))
