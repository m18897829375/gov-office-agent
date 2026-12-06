# -*- coding: utf-8 -*-
"""临时：打印将入库的新增条目（含 gold_answer 全文），供人工复核。"""
import json
import sys

sys.stdout.reconfigure(encoding="utf-8")
import s1_topup_build as B  # noqa: E402

for sel in B.SEL:
    it = B.find(sel)
    if not it:
        print("!!", sel["qkey"])
        continue
    q = B.norm_q(it["question"])
    print(f"=== {it['origin']} | {it['url']}")
    print(f"Q: {q}")
    print(f"pub={it['pubdate']} org={it['org']}")
    print(f"A({len(it['answer'])}): {it['answer']}")
    print(f"sub={sel['sub']} diff={sel['diff']} risk={sel['risk']} split={sel['split']}")
    print()
