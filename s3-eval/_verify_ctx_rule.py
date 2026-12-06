# -*- coding: utf-8 -*-
"""Reverse-engineer the E184 contexts.json generation rule against the 40-item sets."""
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")
BASE = os.path.dirname(os.path.abspath(__file__))

SETS = {
    "s1-v1": "s1-eval-set-v1.jsonl",
    "s2-v1": "s2-eval-set-v1.jsonl",
    "s2-v1.1": "s2-eval-set-v1.1.jsonl",
    "agent-s3-v1": "s3-eval-set-v2.jsonl",
    "agent-s3-v2": "s3-eval-set-v2.jsonl",
    "agent-s3-v3": "s3-eval-set-v2.jsonl",
    "agent-s3-v4": "s3-eval-set-v2.jsonl",
}


def load(p):
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


ctx = json.load(open(os.path.join(BASE, "contexts.json"), encoding="utf-8"))
sets = {k: {r["id"]: r for r in load(os.path.join(BASE, v))} for k, v in SETS.items()}

ok = bad = 0
for row in ctx:
    rec = sets[row["run"]].get(row["id"])
    if rec is None:
        print("NO REC", row["run"], row["id"])
        bad += 1
        continue
    inp, exp = rec.get("input") or {}, rec.get("expected") or {}
    docs = [d for d in (inp.get("documents") or []) if isinstance(d, dict)]
    mats = []
    for i, d in enumerate(docs, 1):
        t = (d.get("text") or "").strip()
        if not t:
            continue
        title = (d.get("title") or "").strip()
        mats.append("【材料%d】%s\n%s" % (i, title, t))
    materials = "\n\n".join(mats)
    c = (inp.get("context") or "").strip()
    ctx_task = (c + "\n" if c else "") + "（输出形态：%s）" % (exp.get("output_type") or "")
    diffs = []
    if row["query"] != rec.get("query", ""):
        diffs.append("query")
    if row["context_or_task"] != ctx_task:
        diffs.append("ctx")
    if row["materials_text"] != materials:
        diffs.append("mat")
    if row["gold"] != exp:
        diffs.append("gold")
    if diffs:
        bad += 1
        print("DIFF", row["run"], row["id"], diffs)
        if "ctx" in diffs:
            print("  got  =", repr(row["context_or_task"][:200]))
            print("  want =", repr(ctx_task[:200]))
        if "mat" in diffs:
            print("  mat got len", len(row["materials_text"]), "want", len(materials))
            print("  got  =", repr(row["materials_text"][:160]))
            print("  want =", repr(materials[:160]))
        if "gold" in diffs:
            print("  gold got =", json.dumps(row["gold"], ensure_ascii=False)[:150])
            print("  gold want=", json.dumps(exp, ensure_ascii=False)[:150])
    else:
        ok += 1

print("exact=%d diff=%d total=%d" % (ok, bad, len(ctx)))
