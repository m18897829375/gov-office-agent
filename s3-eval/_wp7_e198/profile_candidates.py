# -*- coding: utf-8 -*-
"""WP7：候选「本地经办细节 / 政策依据」画像，用于拒答集筛选。"""
import json
import re
from pathlib import Path

OUT = Path(__file__).resolve().parent
sel = json.loads((OUT / "selected_pool.json").read_text("utf-8"))
PHONE = re.compile(r"1[3-9]\d{9}|0\d{2,3}[-－]\d{7,8}")
LOC = re.compile(r"窗口|地址[:：]|咨询电话|办理地点|大厅|服务中心|号")
DOC = re.compile(r"《[^》]{2,40}》")

for r in sel:
    g = r["answer"]
    ph, lo, docs = PHONE.findall(g), LOC.findall(g), DOC.findall(g)
    print(f"{r['origin'][:15]:16s} ph={len(ph)} loc={len(lo):2d} docs={len(docs)} "
          f"{str(ph[:2]):26s} | {r['question'][:40]}")
