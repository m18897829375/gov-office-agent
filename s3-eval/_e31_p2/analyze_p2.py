#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P2 结果汇总：三轮（A/B/nocalib）分布、投票、needs_human、token/成本、A-B 翻转、异常。"""
import hashlib
import json
import os
import sys
from collections import Counter

D = os.path.dirname(os.path.abspath(__file__))
FILES = {"A": "results_a.jsonl", "B": "results_b.jsonl", "C": "results_nocalib.jsonl"}
PRICE = {"miss": 0.28 / 1e6, "hit": 0.028 / 1e6, "out": 0.42 / 1e6}


def load(name):
    rows = []
    bad = 0
    p = os.path.join(D, FILES[name])
    for line in open(p, encoding="utf-8"):
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            bad += 1
    return rows, bad


def md5(p):
    return hashlib.md5(open(p, "rb").read()).hexdigest()


def summarize(name, rows, bad):
    pt = sum(r.get("prompt_tokens", 0) for r in rows)
    ct = sum(r.get("completion_tokens", 0) for r in rows)
    ch = sum(r.get("cache_hit_tokens", 0) for r in rows)
    cost = (pt - ch) * PRICE["miss"] + ch * PRICE["hit"] + ct * PRICE["out"]
    flat = pt * PRICE["miss"] + ct * PRICE["out"]
    return {
        "name": name,
        "n": len(rows), "badjson": bad,
        "uniq": len({(r["run"], r["id"]) for r in rows}),
        "overall": dict(Counter(r.get("overall") for r in rows)),
        "gold": dict(Counter(r.get("gold_overall") for r in rows)),
        "vote_items": sum(1 for r in rows if r.get("n_votes", 1) > 1),
        "vote_splits": sum(1 for r in rows if r.get("vote_split")),
        "n_calls": sum(r.get("n_calls", 1) for r in rows),
        "needs_human": sum(1 for r in rows if r.get("needs_human")),
        "reasons": dict(Counter(x for r in rows for x in (r.get("human_reasons") or []))),
        "data_flagged": [(r["run"], r["id"], r["data_flag"]) for r in rows if r.get("data_flag")],
        "match": sum(1 for r in rows if r.get("overall") == r.get("gold_overall")),
        "match_attr": sum(1 for r in rows if not r.get("data_flag") and r.get("overall") == r.get("gold_overall")),
        "n_attr": sum(1 for r in rows if not r.get("data_flag")),
        "pt": pt, "ct": ct, "ch": ch, "hit_ratio": round(ch / pt, 4) if pt else 0.0,
        "cost": round(cost, 4), "cost_flat": round(flat, 4),
        "lat_sum_s": round(sum(r.get("latency_ms", 0) for r in rows) / 1000, 1),
        "wall_s": round(sum(r.get("wall_ms", 0) for r in rows) / 1000, 1),
        "avg_lat_ms": round(sum(r.get("latency_ms", 0) for r in rows) / len(rows), 1),
        "errors": sum(1 for r in rows if r.get("error")),
        "no_verdict": sum(1 for r in rows if not r.get("overall")),
        "ladder_flips": sum(1 for r in rows if r.get("ladder_flip")),
        "conflicts": sum(1 for r in rows if r.get("e0_conflict")),
        "conflict_types": dict(Counter(r.get("conflict_type") for r in rows if r.get("conflict_type"))),
        "note_src": dict(Counter(r.get("conflict_note_source") for r in rows)),
        "salvaged_votes": sum(1 for r in rows for v in (r.get("votes") or []) if v.get("salvaged")),
        "unparsed_votes": sum(1 for r in rows for v in (r.get("votes") or []) if not v.get("parsed")),
        "scen_overall": {s: dict(Counter(r.get("overall") for r in rows if r.get("scenario") == s))
                         for s in ("s1", "s2", "s3", "s4", "s5")},
        "scen_match": {s: [sum(1 for r in rows if r.get("scenario") == s and r.get("overall") == r.get("gold_overall")),
                           sum(1 for r in rows if r.get("scenario") == s)]
                       for s in ("s1", "s2", "s3", "s4", "s5")},
        "md5": md5(os.path.join(D, FILES[name])),
    }


def main():
    A, badA = load("A")
    B, badB = load("B")
    C, badC = load("C")
    sa, sb, sc = summarize("A", A, badA), summarize("B", B, badB), summarize("C", C, badC)
    da = {(r["run"], r["id"]): r for r in A}
    db = {(r["run"], r["id"]): r for r in B}
    dc = {(r["run"], r["id"]): r for r in C}
    flips_ab = [(k[0], k[1], da[k]["scenario"], da[k]["overall"], db[k]["overall"], da[k]["gold_overall"],
                 [v["overall"] for v in da[k]["votes"]], [v["overall"] for v in db[k]["votes"]],
                 da[k]["n_votes"], db[k]["n_votes"]) for k in sorted(da) if da[k]["overall"] != db[k]["overall"]]
    flips_ac = [(k[0], k[1], da[k]["scenario"], da[k]["overall"], dc[k]["overall"], da[k]["gold_overall"])
                for k in sorted(da) if da[k]["overall"] != dc[k]["overall"]]
    fab_changes = [(k[0], k[1], da[k]["fab_coarse"], db[k]["fab_coarse"]) for k in sorted(da)
                   if da[k]["fab_coarse"] != db[k]["fab_coarse"]]
    s1 = [r for r in A if r["scenario"] == "s1"]
    s1c = [r for r in C if r["scenario"] == "s1"]
    s1_diff = [(r["id"], r["overall"], dc[(r["run"], r["id"])]["overall"], r["gold_overall"])
               for r in s1 if r["overall"] != dc[(r["run"], r["id"])]["overall"]]
    tot = {k: sa[k] + sb[k] + sc[k] for k in ("pt", "ct", "ch", "cost", "cost_flat", "lat_sum_s", "wall_s", "n_calls")}
    tot["hit_ratio"] = round(tot["ch"] / tot["pt"], 4)
    tot["vote_items"] = sa["vote_items"] + sb["vote_items"] + sc["vote_items"]
    tot["n"] = 210
    out = {"A": sa, "B": sb, "C": sc, "flips_ab": flips_ab, "flips_ac": flips_ac,
           "fab_changes": fab_changes, "s1_diff": s1_diff, "total": tot,
           "s1": {"A": [sum(1 for r in s1 if r["overall"] == r["gold_overall"]), len(s1),
                       dict(Counter(r["overall"] for r in s1))],
                  "C": [sum(1 for r in s1c if r["overall"] == r["gold_overall"]), len(s1c),
                        dict(Counter(r["overall"] for r in s1c))]}}
    with open(os.path.join(D, "summary_p2.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
