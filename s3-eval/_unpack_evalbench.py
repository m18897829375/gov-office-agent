#!/usr/bin/env python
"""Unpack the evalbench bundle into /root/autodl-tmp/evalbench/data/<run>/<id>.md"""
import json
import os
import sys

BASE = "/root/autodl-tmp/evalbench/data"
BUNDLE = "/root/autodl-tmp/evalbench/data/_evalbench_bundle.json"


def main() -> int:
    with open(BUNDLE, "r", encoding="utf-8") as fh:
        rows = json.load(fh)
    written = 0
    for r in rows:
        d = os.path.join(BASE, r["run"])
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, r["id"] + ".md")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(r["output_md"])
        written += 1
    print("unpacked=%d" % written)
    counts = {}
    for r in rows:
        counts[r["run"]] = counts.get(r["run"], 0) + 1
    for k in sorted(counts):
        print("  %-12s %d" % (k, counts[k]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
