# -*- coding: utf-8 -*-
"""临时：审阅候选问答（长度、问句、是否与已入库 53 条重复）。"""
import json
import re
import sys
from collections import Counter

sys.stdout.reconfigure(encoding="utf-8")
from s1_util import DIR  # noqa: E402

cands = json.loads((DIR / "_s1_topup_candidates.json").read_text(encoding="utf-8"))
old = [json.loads(ln) for ln in (DIR / "s1-eval-set-v1.jsonl").open(encoding="utf-8") if ln.strip()]
oldq = {re.sub(r"\s+", "", r["query"]) for r in old}


def n(s: str) -> str:
    return re.sub(r"\s+", "", s)


print(f"候选 {len(cands)}；已入库 {len(old)}")
dup = Counter(n(c["question"]) for c in cands)
print("候选内重复问句组数:", sum(1 for k, v in dup.items() if v > 1))
for k, v in dup.items():
    if v > 1:
        print(f"   x{v} {k[:40]}")

only = sys.argv[1] if len(sys.argv) > 1 else ""
for i, c in enumerate(cands):
    if only and c["origin"] != only:
        continue
    a = c["answer"]
    flag = []
    if n(c["question"]) in oldq:
        flag.append("OLD")
    if dup[n(c["question"])] > 1:
        flag.append("DUP")
    if len(a) < 70:
        flag.append("SHORT")
    print(f"{i:3d} {c['origin'][:12]:12s} len={len(a):4d} {'/'.join(flag):8s} "
          f"{c['question'][:46]}  {c['url'].split('/')[-1]}")
