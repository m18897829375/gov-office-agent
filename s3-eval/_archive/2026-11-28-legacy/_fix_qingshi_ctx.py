# -*- coding: utf-8 -*-
"""修正新增请示样本的 context：删除原文请示语的直接引用（真泄漏），保留要素描述。"""
import json
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
SET = Path("s2-eval-set-v1.jsonl")
rows = [json.loads(ln) for ln in SET.read_text("utf-8").splitlines() if ln.strip()]

TAIL_RE = re.compile(r"；结尾须使用「[^」]{2,20}」")
fixed = 0
for r in rows:
    if r.get("origin") != "local-gov-openinfo":
        continue
    ctx = r["input"]["context"]
    new = TAIL_RE.sub("；结尾须有明确、得体的请示语", ctx)
    if new != ctx:
        r["input"]["context"] = new
        fixed += 1

SET.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
print(f"修正 {fixed} 条 context（去掉原文请示语引用）")

# 复核
def norm(s): return re.sub(r"\s+", "", s or "")
def grams(s, n=8):
    s = norm(s); return {s[i:i+n] for i in range(max(0, len(s)-n+1))}
over = []
for r in rows:
    if r.get("origin") != "local-gov-openinfo":
        continue
    g, c = grams(r["expected"]["gold_answer"]), grams(r["input"]["context"])
    over.append((len(c & g) / len(g), r["id"]))
over.sort(reverse=True)
print("请示类 ÷gold 8-gram：", [(round(o, 4), i) for o, i in over])
print("超 5% 条数：", sum(1 for o, _ in over if o > 0.05))
