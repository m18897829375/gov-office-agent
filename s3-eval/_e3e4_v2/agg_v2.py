# -*- coding: utf-8 -*-
"""Aggregate v2 (30 items): flip rate, latency, tokens, gold agreement, per-scenario
breakdown, no-material marking, and E184 same-arm comparison (full + overlapping items)."""
import json
import os
import sys
from collections import Counter, defaultdict

V2 = "/root/autodl-tmp/evalbench/arm_e3e4_v2"
E184 = "/root/autodl-tmp/evalbench/arm_e3e4"
GOLD2 = os.path.join(V2, "data", "eval-gold-verdicts-v2.jsonl")

DIMS = ("overall", "faithfulness", "structure", "citation")


def load(p):
    rows = []
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    rows.append(json.loads(line))
    return rows


def pct(a, b):
    return round(a / b, 3) if b else None


def summary(rows, name):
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
        "avg_prompt_tokens": round(pt / n, 1), "avg_completion_tokens": round(ct / n, 1),
        "avg_latency_ms": round(sum(lat) / n, 1),
        "p50_latency_ms": lat[n // 2], "p90_latency_ms": lat[max(int(n * 0.9) - 1, 0)],
        "max_latency_ms": lat[-1],
        "overall_dist": dict(Counter(r["overall"] for r in rows)),
        "faith_dist": dict(Counter(r["faithfulness"] for r in rows)),
        "struct_dist": dict(Counter(r["structure"] for r in rows)),
        "cite_dist": dict(Counter(r["citation"] for r in rows)),
        "fab_none": sum(1 for r in rows if r["fabrication"] == "none"),
        "fab_top": Counter(r["fabrication"] for r in rows).most_common(8),
    })
    return out


def flip(rows):
    by = defaultdict(dict)
    for r in rows:
        by[(r["run"], r["id"])][r["run_no"]] = r
    keys = [k for k, v in by.items() if 1 in v and 2 in v]
    res = {}
    for dim in ("overall", "faithfulness", "structure", "citation", "fabrication"):
        fl = [(k, by[k][1][dim], by[k][2][dim]) for k in keys if by[k][1][dim] != by[k][2][dim]]
        res[dim] = {"n_pairs": len(keys), "flips": len(fl), "rate": pct(len(fl), len(keys)),
                    "items": [{"run": k[0], "id": k[1], "r1": a, "r2": b} for k, a, b in fl]}
    return res


def gold_agree(rows, gold):
    by = defaultdict(dict)
    for r in rows:
        by[(r["run"], r["id"])][r["run_no"]] = r
    res = {}
    for dim in DIMS:
        for rn in (1, 2):
            ok = tot = 0
            for k, v in by.items():
                if rn not in v or k not in gold:
                    continue
                tot += 1
                ok += v[rn][dim] == gold[k][dim]
            res["%s_run%d" % (dim, rn)] = {"agree": ok, "n": tot, "rate": pct(ok, tot)}
    for rn in (1, 2):
        ok = tot = 0
        for k, v in by.items():
            if rn not in v or k not in gold:
                continue
            tot += 1
            ok += (v[rn]["fabrication"] == "none") == (gold[k]["fabrication"] == "none")
        res["fab_none_run%d" % rn] = {"agree": ok, "n": tot, "rate": pct(ok, tot)}
    for rn in (1, 2):
        ok = tot = 0
        for k, v in by.items():
            if rn not in v or k not in gold:
                continue
            tot += 1
            ok += (v[rn]["overall"] == "合格") == (gold[k]["overall"] == "合格")
        res["passbin_run%d" % rn] = {"agree": ok, "n": tot, "rate": pct(ok, tot)}
    return res


def by_scenario(rows, gold, ctxmeta):
    """Per-scenario verdict distribution (both runs pooled) + agreement."""
    out = {}
    for scen in ("s1", "s2", "s3", "s4", "s5"):
        sub = [r for r in rows if ctxmeta[(r["run"], r["id"])]["scenario"] == scen]
        if not sub:
            continue
        e = {"n": len(sub),
             "overall": dict(Counter(r["overall"] for r in sub)),
             "faith": dict(Counter(r["faithfulness"] for r in sub)),
             "struct": dict(Counter(r["structure"] for r in sub)),
             "cite": dict(Counter(r["citation"] for r in sub)),
             "fab_none": sum(1 for r in sub if r["fabrication"] == "none")}
        for dim in DIMS:
            ok = sum(1 for r in sub if (r["run"], r["id"]) in gold
                     and r[dim] == gold[(r["run"], r["id"])][dim])
            e["agree_" + dim] = {"agree": ok, "n": len(sub), "rate": pct(ok, len(sub))}
        out[scen] = e
    return out


def main():
    gold = {}
    with open(GOLD2, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                g = json.loads(line)
                gold[(g["run"], g["id"])] = g
    ctxs = json.load(open(os.path.join(V2, "contexts.snapshot.json"), encoding="utf-8"))
    ctxmeta = {(c["run"], c["id"]): {"scenario": None, "has_material": bool((c["materials_text"] or "").strip()),
                                     "material_chars": len(c["materials_text"] or "")} for c in ctxs}
    for k in ctxmeta:
        ctxmeta[k]["scenario"] = gold[k]["scenario"] if k in gold else None
    no_mat = sorted([k for k, v in ctxmeta.items() if not v["has_material"]])

    e3 = load(os.path.join(V2, "results_e3.jsonl"))
    e4 = load(os.path.join(V2, "results_e4.jsonl"))
    e3o = load(os.path.join(E184, "results_e3.jsonl"))
    e4o = load(os.path.join(E184, "results_e4.jsonl"))

    report = {
        "dataset": {
            "n_items": len(gold),
            "per_run": dict(Counter(k[0] for k in gold)),
            "per_scenario": dict(Counter(g["scenario"] for g in gold.values())),
            "gold_overall": dict(Counter(g["overall"] for g in gold.values())),
            "gold_faith": dict(Counter(g["faithfulness"] for g in gold.values())),
            "gold_structure": dict(Counter(g["structure"] for g in gold.values())),
            "gold_citation": dict(Counter(g["citation"] for g in gold.values())),
            "gold_fab_none": sum(1 for g in gold.values() if g["fabrication"] == "none"),
            "no_material_items": [{"run": k[0], "id": k[1]} for k in no_mat],
            "no_material_n": len(no_mat),
            "material_chars_total": sum(v["material_chars"] for v in ctxmeta.values()),
        },
        "v2": {}, "e184": {}, "overlap": {},
    }
    for name, rows in (("E3", e3), ("E4", e4)):
        report["v2"][name] = {
            "summary": summary(rows, name),
            "flip": flip(rows),
            "gold": gold_agree(rows, gold),
            "by_scenario": by_scenario(rows, gold, ctxmeta),
            "no_material": {
                "n_rows": sum(1 for r in rows if (r["run"], r["id"]) in no_mat),
                "overall": dict(Counter(r["overall"] for r in rows if (r["run"], r["id"]) in no_mat)),
                "faith": dict(Counter(r["faithfulness"] for r in rows if (r["run"], r["id"]) in no_mat)),
            },
        }
        if name == "E4" and rows:
            report["v2"][name]["detail_avg"] = {
                "avg_claims": round(sum(r["detail"]["n_claims"] for r in rows) / len(rows), 1),
                "avg_supported": round(sum(r["detail"]["n_supported"] for r in rows) / len(rows), 1),
                "avg_contradicted": round(sum(r["detail"]["n_contradicted"] for r in rows) / len(rows), 1),
                "total_claim_calls": sum(r["detail"]["n_claims"] for r in rows),
                "degenerate": sum(1 for r in rows if r["detail"].get("degenerate")),
            }
    for name, rows in (("E3", e3o), ("E4", e4o)):
        report["e184"][name] = {"summary": summary(rows, name)}
        if name == "E4" and rows:
            report["e184"][name]["detail_avg"] = {
                "avg_claims": round(sum(r["detail"]["n_claims"] for r in rows) / len(rows), 1),
                "total_claim_calls": sum(r["detail"]["n_claims"] for r in rows),
            }

    # overlap: same (run,id) judged in both rounds
    for name, new, old in (("E3", e3, e3o), ("E4", e4, e4o)):
        newk = {(r["run"], r["id"]) for r in new}
        oldk = {(r["run"], r["id"]) for r in old}
        ov = sorted(newk & oldk)
        e = {"n_items": len(ov), "items": [{"run": r, "id": i} for r, i in ov]}
        if ov:
            for dim in DIMS:
                same = tot = 0
                for r in new:
                    if (r["run"], r["id"]) not in ov:
                        continue
                    o = [x for x in old if (x["run"], x["id"]) == (r["run"], r["id"]) and x["run_no"] == r["run_no"]]
                    if not o:
                        continue
                    tot += 1
                    same += r[dim] == o[0][dim]
                e["same_verdict_" + dim] = {"same": same, "n": tot, "rate": pct(same, tot)}
            e["new_overall"] = dict(Counter(r["overall"] for r in new if (r["run"], r["id"]) in ov))
            e["old_overall"] = dict(Counter(r["overall"] for r in old if (r["run"], r["id"]) in ov))
        report["overlap"][name] = e

    with open(os.path.join(V2, "aggregate_v2.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    print(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
