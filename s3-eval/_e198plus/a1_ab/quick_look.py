# -*- coding: utf-8 -*-
"""快速对照：base vs ab 的 judge 分布与岱岳逐条翻转。"""
import collections
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent

B = {r["id"]: r for r in (json.loads(l) for l in
                          (ROOT / "_e197_v5/judge/judge_all.jsonl").read_text(encoding="utf-8").splitlines() if l.strip())}
A = {r["id"]: r for r in (json.loads(l) for l in
                          (HERE / "judge_ab_v2.jsonl").read_text(encoding="utf-8").splitlines() if l.strip())}


def st(m, o=None):
    rows = [r for r in m.values() if o is None or r["origin"] == o]
    c = collections.Counter(r["overall"] for r in rows)
    n = len(rows)
    return "%d/%d=%.1f%% (边界%d,不合格%d)" % (c["合格"], n, 100.0 * c["合格"] / n, c["边界"], c["不合格"])


for o in ["daiyue", "decheng", "lixia", "chiping", None]:
    print("%-9s base %-30s | ab %-30s" % (o or "ALL", st(B, o), st(A, o)))

print("\n[daiyue] 逐条翻转（judge v2 base -> ab）")
for pid in sorted(p for p in B if B[p]["origin"] == "daiyue"):
    x, y = B[pid], A[pid]
    if x["overall"] != y["overall"]:
        print("  %s %s -> %s  %s fab=%s" % (pid, x["overall"], y["overall"],
                                            json.dumps(y["scores"], ensure_ascii=False),
                                            y["fabrication"]))

print("\n[全量] 所有翻转")
for pid in sorted(B):
    x, y = B[pid], A[pid]
    if x["overall"] != y["overall"]:
        print("  %-14s %-9s %s -> %s" % (pid, y["origin"], x["overall"], y["overall"]))
