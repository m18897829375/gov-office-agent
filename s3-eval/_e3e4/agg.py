# -*- coding: utf-8 -*-
"""汇总 E3/E4：翻转率、延迟、token、与金标一致性。"""
import json
import os
import sys
from collections import Counter, defaultdict

ARM = "/root/autodl-tmp/evalbench/arm_e3e4"
GOLD = "/root/autodl-tmp/evalbench/data/eval-gold-verdicts.jsonl"


def load(p):
    rows = []
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    rows.append(json.loads(line))
    return rows


def summarize(rows, name):
    n = len(rows)
    out = {"arm": name, "n": n}
    if not n:
        return out
    pt = sum(r.get("prompt_tokens", 0) for r in rows)
    ct = sum(r.get("completion_tokens", 0) for r in rows)
    lat = sorted(r["latency_ms"] for r in rows)
    out.update({
        "errors": sum(1 for r in rows if r.get("error")),
        "prompt_tokens": pt, "completion_tokens": ct, "total_tokens": pt + ct,
        "avg_latency_ms": round(sum(lat) / n, 1),
        "p50_latency_ms": lat[n // 2], "p90_latency_ms": lat[int(n * 0.9) - 1],
        "max_latency_ms": lat[-1],
        "overall_dist": dict(Counter(r["overall"] for r in rows)),
        "faith_dist": dict(Counter(r["faithfulness"] for r in rows)),
        "struct_dist": dict(Counter(r["structure"] for r in rows)),
        "cite_dist": dict(Counter(r["citation"] for r in rows)),
        "fab_none": sum(1 for r in rows if r["fabrication"] == "none"),
        "fab_top": Counter(r["fabrication"] for r in rows).most_common(6),
    })
    return out


def flip(rows):
    by = defaultdict(dict)
    for r in rows:
        by[(r["run"], r["id"])][r["run_no"]] = r
    keys = [k for k, v in by.items() if 1 in v and 2 in v]
    res = {}
    for dim in ("overall", "faithfulness", "structure", "citation", "fabrication"):
        fl = [(k, by[k][1][dim], by[k][2][dim]) for k in keys
              if by[k][1][dim] != by[k][2][dim]]
        res[dim] = {"n_pairs": len(keys), "flips": len(fl),
                    "rate": round(len(fl) / max(len(keys), 1), 3),
                    "items": [{"run": k[0], "id": k[1], "r1": a, "r2": b} for k, a, b in fl]}
    return res


def gold_agree(rows, gold, arm):
    by = defaultdict(dict)
    for r in rows:
        by[(r["run"], r["id"])][r["run_no"]] = r
    res = {}
    for dim in ("overall", "faithfulness", "structure", "citation"):
        for rn in (1, 2):
            ok = tot = 0
            for k, v in by.items():
                if rn not in v or k not in gold:
                    continue
                tot += 1
                ok += v[rn][dim] == gold[k][dim]
            res["%s_run%d" % (dim, rn)] = {"agree": ok, "n": tot, "rate": round(ok / max(tot, 1), 3)}
    # fab 二值（none / 有编造）
    for rn in (1, 2):
        ok = tot = 0
        for k, v in by.items():
            if rn not in v or k not in gold:
                continue
            tot += 1
            a = v[rn]["fabrication"] == "none"
            b = gold[k]["fabrication"] == "none"
            ok += a == b
        res["fab_none_run%d" % rn] = {"agree": ok, "n": tot, "rate": round(ok / max(tot, 1), 3)}
    # 合格 二值
    for rn in (1, 2):
        ok = tot = 0
        for k, v in by.items():
            if rn not in v or k not in gold:
                continue
            tot += 1
            ok += (v[rn]["overall"] == "合格") == (gold[k]["overall"] == "合格")
        res["passbin_run%d" % rn] = {"agree": ok, "n": tot, "rate": round(ok / max(tot, 1), 3)}
    return res


def main():
    gold = {}
    with open(GOLD, encoding="utf-8") as f:
        for line in f:
            g = json.loads(line)
            gold[(g["run"], g["id"])] = g
    e3 = load(os.path.join(ARM, "results_e3.jsonl"))
    e4 = load(os.path.join(ARM, "results_e4.jsonl"))
    report = {"gold_counts": {
        "overall": dict(Counter(g["overall"] for g in gold.values())),
        "faithfulness": dict(Counter(g["faithfulness"] for g in gold.values())),
        "structure": dict(Counter(g["structure"] for g in gold.values())),
        "citation": dict(Counter(g["citation"] for g in gold.values())),
        "fab_none": sum(1 for g in gold.values() if g["fabrication"] == "none")}}
    for name, rows in (("E3", e3), ("E4", e4)):
        report[name] = {"summary": summarize(rows, name), "flip": flip(rows),
                        "gold": gold_agree(rows, gold, name)}
    # E4 明细
    if e4:
        report["E4"]["detail_avg"] = {
            "avg_claims": round(sum(r["detail"]["n_claims"] for r in e4) / len(e4), 1),
            "avg_supported": round(sum(r["detail"]["n_supported"] for r in e4) / len(e4), 1),
            "avg_contradicted": round(sum(r["detail"]["n_contradicted"] for r in e4) / len(e4), 1),
            "total_claim_calls": sum(r["detail"]["n_claims"] for r in e4),
            "degenerate": sum(1 for r in e4 if r["detail"].get("degenerate")),
        }
    with open(os.path.join(ARM, "aggregate.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    print(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()