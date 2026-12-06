# -*- coding: utf-8 -*-
"""临时体检：corpus-additions 质量表（不进交付物）。"""
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
rows = [json.loads(l) for l in (HERE.parent / "corpus-additions.jsonl").read_text("utf-8").splitlines() if l.strip()]
print("n", len(rows))
for r in rows:
    tc, uc = r["title_check"], r["url_check"]
    flag = "" if tc["score"] >= 1.0 else f"TITLE{tc['score']}"
    if not uc["meta_url"]:
        flag += " noMeta"
    print(f"{r['doc_id']} {r['chars']:5d} {r['doc_type'][:4]} {flag:16s} {r['title'][:46]}")

print()
pat = re.compile(r"(字体大小|分享到|扫一扫|网站地图|主办单位|版权所有|ICP备|责任编辑|打印本页|返回首页|当前位置)")
for r in rows:
    hits = [l for l in r["text"].splitlines() if pat.search(l)]
    if hits:
        print("CHROME-LEFT", r["doc_id"], hits[:3])
