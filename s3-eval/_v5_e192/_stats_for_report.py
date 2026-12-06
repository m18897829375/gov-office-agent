# -*- coding: utf-8 -*-
"""汇总报告需要的数字：各 FIX 在 227 行上的触发行数 + 关键样本对照。"""
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
D = Path(__file__).resolve().parent.parent
rows5 = {(r["id"], r["group"]): r for r in
         (json.loads(l) for l in (D / "_v5_e192/rescore_v5.jsonl").read_text(encoding="utf-8").splitlines() if l.strip())}
rows4 = {(r["id"], r["group"]): r for r in
         (json.loads(l) for l in (D / "_v5_e192/rescore_v4.jsonl").read_text(encoding="utf-8").splitlines() if l.strip())}

print("== 触发行数（v5, 227 行）")
for k in ("action_unsupported", "omission_missing", "docno_ghost", "legal_unsourced",
          "era_mismatch", "transcribe_suspect", "low_traceability", "semantic_misbind",
          "refusal_ok", "tense_flip_level"):
    ids = [f"{i}@{g}" for (i, g), r in rows5.items() if r.get(k)]
    print(f"{k:22} {len(ids):3}  {ids[:6]}")

print("\n== tense_flip_level 分布", {v: sum(1 for r in rows5.values() if r.get('tense_flip_level') == v)
                                   for v in ('none', 'warn', 'flag')})
print("== run_class(v5)", {v: sum(1 for r in rows5.values() if r.get('run_class') == v)
                           for v in ('ok', 'degraded', 'loop_exhausted', 'unknown')})
print("== verdict(v5)", {v: sum(1 for r in rows5.values() if r.get('verdict') == v)
                         for v in ('pass', 'borderline', 'fail')})
print("== verdict(v4)", {v: sum(1 for r in rows4.values() if r.get('v4_verdict') == v)
                         for v in ('pass', 'borderline', 'fail')})

print("\n== 关键样本")
for pid, g in (("s3-dc-0032", "d"), ("s3-dc-0007", "d"), ("s3-lx-0005", "d"),
               ("s3-lx-0015", "d"), ("s3-lx-0008", "d"), ("s3-real-0001", "d"),
               ("s3-dc-0024", "d"), ("s3-dc-0011", "d")):
    a, b = rows4.get((pid, g)), rows5.get((pid, g))
    if not a or not b:
        print(pid, g, "缺行")
        continue
    print(f"-- {pid}@{g}")
    for f in ("run_class", "verdict", "v4_verdict", "r8_num_traceable", "transcribe_suspect",
              "gram4_material_cov", "tense_flip_level", "action_unsupported", "action_count",
              "omission_missing", "r3_answerable_recall", "r5_ghost_orgs", "r5b_generic_loss",
              "semantic_misbind", "r10_deadline_ghost"):
        va = a.get(f) if f != "v4_verdict" else a.get("v4_verdict")
        vb = b.get(f) if f != "v4_verdict" else b.get("verdict")
        if f in ("run_class", "verdict"):
            vb = b.get(f)
        print(f"   {f:22} v4={va!r:28} v5={vb!r}")
