# -*- coding: utf-8 -*-
"""T3a: build contexts.json for the 40 calibration items (arm E1/E2).

Each row: {id, run, scenario, query, context_or_task, materials_text, gold, material_chars, has_material}
materials_text comes from input.documents[*].text (S2/S3; S1 policy-QA usually has none).
No secrets involved.
"""
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")
BASE = os.path.dirname(os.path.abspath(__file__))
GOLD = os.path.join(BASE, "eval-gold-verdicts.jsonl")
SETS = {
    "s1-v1": "s1-eval-set-v1.jsonl",
    "s2-v1": "s2-eval-set-v1.jsonl",
    "s2-v1.1": "s2-eval-set-v1.1.jsonl",
    "s3": "s3-eval-set-v2.jsonl",
}


def load_jsonl(p):
    rows = []
    with open(p, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def index(rows):
    d = {}
    for r in rows:
        d[r.get("id")] = r
    return d


gold_rows = load_jsonl(GOLD)
idx = {}
for k, fn in SETS.items():
    p = os.path.join(BASE, fn)
    idx[k] = index(load_jsonl(p))
    print("set %-8s %-24s rows=%d" % (k, fn, len(idx[k])))

# s2 ids may live in either s2 file; merge for fallback lookup only
s2_any = dict(idx["s2-v1"])
s2_any.update(idx["s2-v1.1"])

out, missing = [], []
for g in gold_rows:
    rid, run, scen = g["id"], g["run"], g["scenario"]
    key = "s3" if run.startswith("agent-s3") else run
    rec = idx.get(key, {}).get(rid)
    if rec is None and scen == "s2":
        rec = s2_any.get(rid)
    if rec is None:
        missing.append((rid, run))
        continue
    inp = rec.get("input") or {}
    exp = rec.get("expected") or {}
    docs = inp.get("documents") or []
    mats = [(d.get("text") or "") for d in docs if isinstance(d, dict)]
    mats = [m for m in mats if m.strip()]
    materials = "\n\n".join(mats)
    ctx = (inp.get("context") or "").strip()
    mk = inp.get("material_kind") or ""
    if mk:
        ctx = (ctx + ("\n【材料类型】" + mk if ctx else "【材料类型】" + mk)).strip()
    out.append({
        "id": rid,
        "run": run,
        "scenario": scen,
        "sub_scenario": rec.get("sub_scenario", ""),
        "query": rec.get("query", ""),
        "context_or_task": ctx,
        "materials_text": materials,
        "gold": exp.get("gold_answer", ""),
        "n_docs": len(mats),
        "material_chars": len(materials),
        "has_material": bool(materials.strip()),
        "verdict_overall": g.get("overall"),
    })

OUTP = os.path.join(BASE, "arm_e1e2_contexts", "contexts.json")
os.makedirs(os.path.dirname(OUTP), exist_ok=True)
with open(OUTP, "w", encoding="utf-8") as fh:
    json.dump(out, fh, ensure_ascii=False, indent=1)

from collections import Counter
print("built=%d missing=%d" % (len(out), len(missing)))
print("per_run=%s" % dict(Counter(r["run"] for r in out)))
print("with_material=%d without=%d" % (sum(r["has_material"] for r in out),
                                       sum(not r["has_material"] for r in out)))
print("no_material_by_scen=%s" % dict(Counter(r["scenario"] for r in out if not r["has_material"])))
print("empty_gold=%d" % sum(1 for r in out if not r["gold"].strip()))
print("material_chars total=%d max=%d" % (sum(r["material_chars"] for r in out),
                                          max(r["material_chars"] for r in out)))
if missing:
    print("MISSING:", missing)
print("OUT=%s" % OUTP)
