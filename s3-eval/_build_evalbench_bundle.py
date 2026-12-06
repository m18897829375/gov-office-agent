#!/usr/bin/env python
"""Collect the 40 gold-verdict calibration entries into a single JSON bundle.

Reads eval-gold-verdicts.jsonl (id + run), locates runs/<run>/<id>/output.md,
and emits a JSON array of {id, run, scenario, verdict..., output_md}.
No secrets are read or written here.
"""
import json
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
GOLD = os.path.join(BASE, "eval-gold-verdicts.jsonl")
RUNS = os.path.join(BASE, "runs")
OUT = os.path.join(BASE, "_evalbench_bundle.json")

rows = []
with open(GOLD, "r", encoding="utf-8") as fh:
    for line in fh:
        line = line.strip()
        if not line:
            continue
        rows.append(json.loads(line))

bundle = []
missing = []
for r in rows:
    rid, run = r["id"], r["run"]
    cand = [
        os.path.join(RUNS, run, rid, "output.md"),
        os.path.join(RUNS, run, rid + ".md"),
    ]
    path = next((p for p in cand if os.path.isfile(p)), None)
    if path is None:
        missing.append({"id": rid, "run": run, "cand": cand})
        continue
    with open(path, "r", encoding="utf-8") as fh:
        text = fh.read()
    entry = dict(r)
    entry["output_md"] = text
    entry["_bytes"] = len(text.encode("utf-8"))
    bundle.append(entry)

with open(OUT, "w", encoding="utf-8") as fh:
    json.dump(bundle, fh, ensure_ascii=False, indent=1)

print("gold_rows=%d bundled=%d missing=%d" % (len(rows), len(bundle), len(missing)))
from collections import Counter
print("per_run=%s" % dict(Counter(e["run"] for e in bundle)))
print("total_md_bytes=%d" % sum(e["_bytes"] for e in bundle))
if missing:
    print("MISSING:", json.dumps(missing, ensure_ascii=False))
    sys.exit(1)
print("OUT=%s" % OUT)
