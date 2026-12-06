# -*- coding: utf-8 -*-
"""Sort the result files into a stable order (run_no, then contexts.json order, then id)
so the deliverable reads deterministically. Content is unchanged, only line order."""
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
ctx = json.load(open(os.path.join(HERE, "contexts.json"), encoding="utf-8"))
order = {(r["run"], r["id"]): i for i, r in enumerate(ctx)}

for name in ("results_e1.jsonl", "results_e2.jsonl"):
    p = os.path.join(HERE, name)
    rows = [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]
    rows.sort(key=lambda r: (r["run_no"], order.get((r["run"], r["id"]), 9999), r["id"]))
    with open(p, "w", encoding="utf-8", newline="\n") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(name, "rows=%d" % len(rows), "keys=%d" % len(rows[0]), list(rows[0]))
