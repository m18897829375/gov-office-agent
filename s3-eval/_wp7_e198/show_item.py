# -*- coding: utf-8 -*-
"""WP7：打印指定候选/条目的完整问答，用于人工判定「不可答」。"""
import json
import sys
from pathlib import Path

S3 = Path(__file__).resolve().parents[1]
OUT = Path(__file__).resolve().parent

which = sys.argv[1] if len(sys.argv) > 1 else "cand"
if which == "cand":
    sel = json.loads((OUT / "selected_pool.json").read_text("utf-8"))
    keys = sys.argv[2:] or ["无房证明", "医保缴费方式", "解押"]
    for r in sel:
        if any(k in r["question"] for k in keys):
            print("=" * 30, r["origin"], r["url"])
            print("Q:", r["question"])
            print("A:", r["answer"])
else:
    rows = [json.loads(l) for l in (S3 / "s1-eval-set-v1.jsonl").read_text("utf-8").splitlines() if l.strip()]
    for r in rows:
        if r["id"] in sys.argv[2:]:
            print("=" * 30, r["id"], r["sub_scenario"])
            print("Q:", r["query"])
            print("A:", r["expected"]["gold_answer"])
            print("req:", r["expected"]["required_citations"])
