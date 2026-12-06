# -*- coding: utf-8 -*-
import json, os, sys
sys.stdout.reconfigure(encoding="utf-8")
B = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
W = os.path.join(B, "_e3_1_work")


def load(p):
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


v1 = json.load(open(os.path.join(W, "contexts_v1_remote.json"), encoding="utf-8"))
v2 = json.load(open(os.path.join(B, "_e3e4_v2", "contexts.snapshot.json"), encoding="utf-8"))
allc = v1 + v2
from collections import Counter
print("mat lens:", Counter((len(c["materials_text"] or "") > 0) for c in allc))
for c in allc:
    if not (c["materials_text"] or "").strip():
        print("no-mat:", c["run"], c["id"], len(c["query"] or ""), len(c["context_or_task"] or ""))

# eval sets for s4 gold errors / s5 gold fields
SET_FILE = {"s4-v1": "s4-eval-set-v1.jsonl", "s5-v1": "s5-eval-set-v1.jsonl",
            "agent-s3-v4": "s3-eval-set-v2.jsonl", "s2-v1.2": "s2-eval-set-v1.2.jsonl",
            "s1-v1": "s1-eval-set-v1.jsonl"}
for run, fn in SET_FILE.items():
    recs = {r["id"]: r for r in load(os.path.join(B, fn))}
    for rid in ("s4-real-0007", "s5-real-0003", "s3-lx-0005", "s2-real-0049", "s1-real-0006"):
        if rid in recs:
            r = recs[rid]
            print("\n===", run, rid, "keys:", sorted(r.keys()))
            exp = r.get("expected") or {}
            print("exp keys:", sorted(exp.keys()))
            print(json.dumps({k: (v if not isinstance(v, (dict, list)) else v) for k, v in exp.items()}, ensure_ascii=False)[:1200])
