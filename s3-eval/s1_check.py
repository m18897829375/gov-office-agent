# -*- coding: utf-8 -*-
"""检查产物：JSONL 结构 + 商河 documents 全文质量。"""
import json
import sys

sys.stdout.reconfigure(encoding="utf-8")
recs = [json.loads(ln) for ln in open("s1-eval-set-v1.jsonl", encoding="utf-8")]
print("条数", len(recs))
KEYS = ["id", "scenario", "sub_scenario", "difficulty", "risk", "input", "query",
        "expected", "real_level", "provenance", "split", "origin"]
bad = 0
for r in recs:
    miss = [k for k in KEYS if k not in r]
    lack = [k for k in ("documents", "context", "qa_site") if k not in r["input"]]
    lk2 = [k for k in ("output_type", "gold_answer", "required_citations", "forbidden_claims")
           if k not in r["expected"]]
    lk3 = [k for k in ("question_url", "answer_url", "site", "fetched_at")
           if k not in r["provenance"]]
    if miss or lack or lk2 or lk3:
        bad += 1
        print("BAD", r["id"], miss, lack, lk2, lk3)
print("字段缺失条数", bad)
print("\n样例（第 1 条）：")
print(json.dumps(recs[0], ensure_ascii=False, indent=1)[:1600])

docs = [(r["id"], r["input"]["documents"][0]) for r in recs if r["input"]["documents"]]
print(f"\n带政策原文全文的条目 {len(docs)}：")
for i, d in docs:
    print(f"  {i} {len(d['text'])}字  {d['title']}")
    print("     开头:", d["text"][:150].replace("\n", " | "))
    print("     结尾:", d["text"][-120:].replace("\n", " | "))
