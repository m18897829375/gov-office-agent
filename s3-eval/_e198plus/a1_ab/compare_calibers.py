# -*- coding: utf-8 -*-
"""v3 / v3+hint / v2 三口径按 origin 对照（一次性诊断脚本）。"""
import collections
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
FILES = {
    "base v2": ROOT / "_e197_v5/judge/judge_all.jsonl",
    "base v3": HERE / "judge_revc_v3.jsonl",
    "base v3+hint": HERE / "judge_revc_v3_hint.jsonl",
    "ab v2": HERE / "judge_ab_v2.jsonl",
    "ab v3": HERE / "judge_ab_v3.jsonl",
}
D = {k: [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
     for k, p in FILES.items() if p.exists()}

for o in ["daiyue", "decheng", "lixia", "chiping", None]:
    print("== %s" % (o or "ALL"))
    for k, rows in D.items():
        sub = [r for r in rows if o is None or r["origin"] == o]
        c = collections.Counter(r["overall"] for r in sub)
        n = len(sub)
        print("   %-13s %2d/%2d = %5.1f%%   边界%2d 不合格%2d" %
              (k, c["合格"], n, 100.0 * c["合格"] / n if n else 0, c["边界"], c["不合格"]))
