# -*- coding: utf-8 -*-
"""Print the first 2 rows of each arm (samples for the report) + zh-pilot comparison."""
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))


def rows(p):
    return [json.loads(l) for l in open(os.path.join(HERE, p), encoding="utf-8") if l.strip()]


def obj(p):
    return json.load(open(os.path.join(HERE, p), encoding="utf-8"))


for p in ("results_e1.jsonl", "results_e2.jsonl"):
    print("#" * 25, p)
    for r in rows(p)[:2]:
        s = dict(r)
        s["reasons"] = {k: (str(v)[:120] if v is not None else None) for k, v in r["reasons"].items()}
        print(json.dumps(s, ensure_ascii=False, indent=1))

print("#" * 25, "zh pilot vs default")
e1 = {(r["run"], r["id"], r["run_no"]): r for r in rows("results_e1.jsonl")}
for p in obj("pilot_zh.json"):
    k = (p["run"], p["id"], 1)
    d = e1.get(k)
    print(
        "%-12s %-12s default F=%s zh F=%s | default R=%s zh R=%s"
        % (
            p["run"],
            p["id"],
            None if not d else round(d["faithfulness_score"], 3) if d["faithfulness_score"] is not None else None,
            round(p["faithfulness_zh"], 3),
            None if not d else round(d["relevancy_score"], 3) if d["relevancy_score"] is not None else None,
            round(p["relevancy_zh"], 3),
        )
    )

print("#" * 25, "repair checks")
for p in ("repair_e1.jsonl", "repair_e2.jsonl"):
    for r in rows(p):
        print(
            "%-22s %-14s r%d F=%s R=%s err=%s"
            % (p, r["id"], r["run_no"], r["faithfulness_score"], r["relevancy_score"], bool(r["error"]))
        )

