#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""compare_anchors.py - WP0 step 7: 7-item anchor comparison, rule +-10%.

Baseline : workspace/runs/b-moe-20261117/d4_anchor.jsonl  (E92 production anchor, 31621/49983 lineage)
Candidate: _envsetup-20261202-g1/runs/*.jsonl (one or more rounds)

Usage:
    python compare_anchors.py [candidate.jsonl ...]

With no args it globs runs/*anchor*.jsonl and groups by `tag`.
"""
from __future__ import annotations

import glob
import json
import os
import sys

BASE = r"C:\Users\ASUS\Desktop\workspace\runs\b-moe-20261117\d4_anchor.jsonl"
HERE = os.path.dirname(os.path.abspath(__file__))
RUNS = os.path.join(HERE, "runs")

ITEMS = [
    ("c1", "ttft_p50_s", "TTFT p50 (s)", "s"),
    ("c1", "tpot_avg_s", "TPOT avg (ms)", "ms"),
    ("c1", "per_seq_tps_avg", "per-seq tok/s", "tps"),
    ("c8", "agg_tps", "aggregate tok/s", "tps"),
    ("c8", "tpot_avg_s", "TPOT avg (ms)", "ms"),
    ("c8", "ttft_p95_s", "TTFT p95 (s)", "s"),
    ("c8", "per_seq_tps_avg", "per-seq tok/s", "tps"),
]


def load(path):
    out = {}
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            r = json.loads(line)
            out[int(r["concurrency"])] = r
    return out


def conv(v, unit):
    return v * 1000.0 if unit == "ms" else v


def main(argv):
    base = load(BASE)
    cands = argv[1:]
    if not cands:
        cands = sorted(glob.glob(os.path.join(RUNS, "*anchor*.jsonl")))
    if not cands:
        print("no candidate jsonl found")
        return 2

    print("baseline: %s" % BASE)
    print("candidates: %s" % ", ".join(os.path.basename(c) for c in cands))
    print()

    rounds = []
    for c in cands:
        rounds.append((os.path.basename(c), load(c)))

    hdr = ["item", "baseline"] + [os.path.basename(c) for c in cands]
    print("| " + " | ".join(hdr) + " |")
    print("|" + "|".join(["---"] * len(hdr)) + "|")

    worst = 0.0
    n_over = 0
    n_item = 0
    for conc, key, label, unit in ITEMS:
        b = conv(base[int(conc[1:])][key], unit)
        row = ["%s %s" % (conc, label), "%.4f" % b]
        for _, r in rounds:
            v = conv(r[int(conc[1:])][key], unit)
            dev = (v - b) / b * 100.0
            row.append("%.4f (%+.2f%%)" % (v, dev))
            n_item += 1
            if abs(dev) > 10.0:
                n_over += 1
            worst = max(worst, abs(dev))
        print("| " + " | ".join(row) + " |")

    print()
    print("items=%d  |dev|>10%%: %d  worst=%.2f%%  verdict=%s"
          % (n_item, n_over, worst, "PASS" if n_over == 0 else "CHECK"))

    print()
    print("## correctness / accounting per round")
    for name, r in rounds:
        for conc in sorted(r):
            x = r[conc]
            print("%s c%d: success=%d/%d errors=%d pct_truncated=%.1f%% "
                  "input=%d output=%d avg_in=%d avg_out=%d finish=%s preempt_delta=%s wait_delta=%s"
                  % (name, conc, x["success"], x["requests"], x["errors"], x["pct_truncated"],
                     x["input_tokens"], x["output_tokens"], x["avg_input_tokens"],
                     x["avg_output_tokens"], x.get("finish_reasons"),
                     (x.get("metrics_delta") or {}).get("vllm:num_preemptions_total"),
                     (x.get("metrics_delta") or {}).get("vllm:num_requests_waiting")))
        # prefix cache hit rate
        for conc in sorted(r):
            md = r[conc].get("metrics_delta") or {}
            q = md.get("vllm:prefix_cache_queries_total")
            h = md.get("vllm:prefix_cache_hits_total")
            if q:
                print("%s c%d prefix_cache_hit_rate=%.4f%% (%s/%s)"
                      % (name, conc, h / q * 100.0, h, q))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
