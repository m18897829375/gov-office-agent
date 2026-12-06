# -*- coding: utf-8 -*-
"""T3a analysis: pass/fail at 0.5, flip rate across the 2 repetitions, latency, tokens,
and agreement with the human gold verdicts."""
import json
import os
import sys
from collections import defaultdict

sys.stdout.reconfigure(encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
THRESH = 0.5
DIMS = {
    "e1": ["faithfulness_score", "relevancy_score", "geval_score"],
    "e2": ["faithfulness_score", "relevancy_score", "context_precision"],
}
NICE = {
    "faithfulness_score": "faithfulness",
    "relevancy_score": "answer_relevancy",
    "geval_score": "geval_zh",
    "context_precision": "context_precision",
}


def verdict(v):
    if v is None:
        return "error"
    return "pass" if v >= THRESH else "fail"


def load(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def gold_verdicts():
    g = {}
    with open(os.path.join(HERE, "gold_copy.jsonl"), encoding="utf-8-sig") as fh:
        for line in fh:
            r = json.loads(line)
            g[(r["run"], r["id"])] = r
    return g


def main():
    e1 = load(os.path.join(HERE, "results_e1.jsonl"))
    e2 = load(os.path.join(HERE, "results_e2.jsonl"))
    out = {"threshold": THRESH, "arms": {}}
    print("rows: e1=%d e2=%d" % (len(e1), len(e2)))

    for arm, rows, dims in (("e1", e1, DIMS["e1"]), ("e2", e2, DIMS["e2"])):
        by_dim = {}
        for dim in dims:
            vals = [r[dim] for r in rows]
            n = len(vals)
            errs = sum(1 for v in vals if v is None)
            ok = [v for v in vals if v is not None]
            passes = sum(1 for v in ok if v >= THRESH)
            # flip across the two repetitions
            per_id = defaultdict(dict)
            for r in rows:
                per_id[(r["run"], r["id"])][r["run_no"]] = r[dim]
            comparable = flips = err_pairs = 0
            deltas = []
            for key, rr in per_id.items():
                if len(rr) < 2:
                    continue
                a, b = rr.get(1), rr.get(2)
                if a is None or b is None:
                    err_pairs += 1
                    continue
                comparable += 1
                deltas.append(abs(a - b))
                if verdict(a) != verdict(b):
                    flips += 1
            by_dim[NICE[dim]] = {
                "n": n,
                "scored": len(ok),
                "error": errs,
                "pass": passes,
                "fail": len(ok) - passes,
                "pass_rate": round(passes / len(ok), 4) if ok else None,
                "mean_score": round(sum(ok) / len(ok), 4) if ok else None,
                "min": round(min(ok), 4) if ok else None,
                "max": round(max(ok), 4) if ok else None,
                "flip_pairs": comparable,
                "flips": flips,
                "flip_rate": round(flips / comparable, 4) if comparable else None,
                "error_pairs": err_pairs,
                "mean_abs_delta": round(sum(deltas) / len(deltas), 4) if deltas else None,
            }

        lat = [r["latency_ms"] for r in rows]
        tok = {"prompt": 0, "completion": 0, "calls": 0}
        for r in rows:
            t = r.get("tokens") or {}
            for k in tok:
                tok[k] += int(t.get(k) or 0)
        # split by context basis
        by_basis = defaultdict(lambda: defaultdict(list))
        for r in rows:
            basis = (r.get("reasons") or {}).get("faithfulness_ctx", "materials")
            for dim in dims:
                if r[dim] is not None:
                    by_basis[basis][NICE[dim]].append(r[dim])
        basis_stats = {
            b: {d: {"n": len(v), "mean": round(sum(v) / len(v), 4)} for d, v in dd.items()}
            for b, dd in by_basis.items()
        }
        by_scen = defaultdict(lambda: defaultdict(list))
        for r in rows:
            for dim in dims:
                if r[dim] is not None:
                    by_scen[r["scenario"]][NICE[dim]].append(r[dim])
        scen_stats = {
            s: {d: {"n": len(v), "mean": round(sum(v) / len(v), 4)} for d, v in dd.items()}
            for s, dd in sorted(by_scen.items())
        }
        out["arms"][arm] = {
            "by_scenario": scen_stats,
            "rows": len(rows),
            "items": len({(r["run"], r["id"]) for r in rows}),
            "dimensions": by_dim,
            "latency_ms": {
                "mean": round(sum(lat) / len(lat), 1),
                "median": sorted(lat)[len(lat) // 2],
                "max": max(lat),
                "total_s": round(sum(lat) / 1000, 1),
            },
            "tokens": tok,
            "token_total": tok["prompt"] + tok["completion"],
            "by_ctx_basis": basis_stats,
            "error_rows": sum(1 for r in rows if r.get("error")),
        }

    # ---- agreement with gold verdicts (per repetition) ----
    gold = gold_verdicts()
    agree = {}
    for arm, rows, dims in (("e1", e1, DIMS["e1"]), ("e2", e2, DIMS["e2"])):
        gmap = {"faithfulness_score": "faithfulness", "geval_score": "structure"}
        res = {}
        for dim in dims:
            key = gmap.get(dim)
            if not key:
                continue
            pairs = 0
            same = 0
            for r in rows:
                g = gold.get((r["run"], r["id"]))
                if not g or r[dim] is None:
                    continue
                gv = g.get(key)
                if gv not in ("pass", "fail"):
                    continue
                pairs += 1
                if verdict(r[dim]) == gv:
                    same += 1
            res[NICE[dim]] = {
                "pairs": pairs,
                "agree": same,
                "agreement": round(same / pairs, 4) if pairs else None,
                "gold_key": key,
            }
        # overall: all arm dims pass vs gold overall 合格
        pairs = same = 0
        for r in rows:
            g = gold.get((r["run"], r["id"]))
            if not g:
                continue
            vals = [r[d] for d in dims if r[d] is not None]
            if not vals:
                continue
            pairs += 1
            arm_overall = "pass" if all(v >= THRESH for v in vals) and len(vals) == len(dims) else "fail"
            gold_overall = "pass" if g.get("overall") == "合格" else "fail"
            if arm_overall == gold_overall:
                same += 1
        res["overall_vs_gold"] = {
            "pairs": pairs,
            "agree": same,
            "agreement": round(same / pairs, 4) if pairs else None,
        }
        agree[arm] = res
    out["gold_agreement"] = agree

    with open(os.path.join(HERE, "summary_e1e2.json"), "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)

    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
