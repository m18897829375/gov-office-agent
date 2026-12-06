# -*- coding: utf-8 -*-
"""Analyze E1/E2 v2 results with the frozen E184 definitions.

threshold = 0.5 (score >= 0.5 -> pass); per-(run,id) flip = run1 vs run2 pass/fail disagree;
error rows are scored-out (None) and counted separately; gold agreement uses gold v2 fields
faithfulness / structure / overall.
"""
import argparse
import json
import os
import statistics
import sys

sys.stdout.reconfigure(encoding="utf-8")

DIMS = {"e1": ["faithfulness", "answer_relevancy", "geval_zh"],
        "e2": ["faithfulness", "answer_relevancy", "context_precision"]}
COL = {"faithfulness": "faithfulness_score", "answer_relevancy": "relevancy_score",
       "geval_zh": "geval_score", "context_precision": "context_precision"}


def load(p):
    with open(p, encoding="utf-8") as fh:
        return [json.loads(x) for x in fh if x.strip()]


def pf(v):
    if v is None:
        return None
    return "pass" if v >= 0.5 else "fail"


def dim_stats(rows, dim):
    vals = [(r, r[COL[dim]]) for r in rows]
    scored = [(r, v) for r, v in vals if v is not None]
    ps = [r for r, v in scored if v >= 0.5]
    fs = [r for r, v in scored if v < 0.5]
    by_pair = {}
    for r, v in scored:
        by_pair.setdefault((r["run"], r["id"]), {})[r["run_no"]] = v
    pairs = {k: v for k, v in by_pair.items() if len(v) == 2}
    flips, err_pairs = 0, 0
    deltas = []
    for k, v in by_pair.items():
        if len(v) < 2:
            err_pairs += 1
            continue
        a, b = v[1], v[2]
        if (a >= 0.5) != (b >= 0.5):
            flips += 1
        deltas.append(abs(a - b))
    out = {
        "n": len(vals),
        "scored": len(scored),
        "error": len(vals) - len(scored),
        "pass": len(ps),
        "fail": len(fs),
        "pass_rate": round(len(ps) / len(scored), 4) if scored else None,
        "mean_score": round(statistics.fmean(v for _, v in scored), 4) if scored else None,
        "min": round(min(v for _, v in scored), 4) if scored else None,
        "max": round(max(v for _, v in scored), 4) if scored else None,
        "flip_pairs": len(pairs),
        "flips": flips,
        "flip_rate": round(flips / len(pairs), 4) if pairs else None,
        "error_pairs": err_pairs,
        "mean_abs_delta": round(statistics.fmean(deltas), 4) if deltas else None,
    }
    return out


def overall_pass(rows, dims):
    """Per-row 'all dimensions pass' (errors count as not pass)."""
    per = {}
    for r in rows:
        ok = True
        star = []
        for d in dims:
            v = r[COL[d]]
            if v is None:
                ok = False
                star.append("error")
            else:
                star.append(pf(v))
                if v < 0.5:
                    ok = False
        per[(r["run"], r["id"], r["run_no"])] = {"pass": ok, "dims": star}
    return per


def gold_map(gold_path):
    g = {}
    for r in load(gold_path):
        g[(r["run"], r["id"])] = r
    return g


def agree(rows, per_row, gold, key):
    pairs = ok = 0
    for r in rows:
        k = (r["run"], r["id"])
        if k not in gold:
            continue
        gv = gold[k].get(key)
        if gv not in ("pass", "fail"):
            continue
        pairs += 1
        if per_row[(r["run"], r["id"], r["run_no"])]["pass"] == (gv == "pass"):
            ok += 1
    return {"pairs": pairs, "agree": ok, "agreement": round(ok / pairs, 4) if pairs else None}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--e1", required=True)
    ap.add_argument("--e2", required=True)
    ap.add_argument("--gold", required=True)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    gold = gold_map(args.gold)
    res = {"threshold": 0.5, "arms": {}, "gold_agreement": {}}

    for arm, path in (("e1", args.e1), ("e2", args.e2)):
        rows = load(path)
        dims = [d for d in DIMS[arm] if any(r[COL[d]] is not None for r in rows)]
        a = {}
        a["rows"] = len(rows)
        a["items"] = len({(r["run"], r["id"]) for r in rows})
        a["dimensions"] = {d: dim_stats(rows, d) for d in dims}

        # per scenario
        scen = {}
        for s in sorted({r["scenario"] for r in rows}):
            sub = [r for r in rows if r["scenario"] == s]
            scen[s] = {d: {"n": sum(1 for r in sub if r[COL[d]] is not None),
                           "mean": (round(statistics.fmean([r[COL[d]] for r in sub if r[COL[d]] is not None]), 4)
                                    if any(r[COL[d]] is not None for r in sub) else None)}
                       for d in dims}
        a["by_scenario"] = scen

        # per ctx basis
        basis = {}
        for b in sorted({r["reasons"].get("faithfulness_ctx") or "?" for r in rows}):
            sub = [r for r in rows if (r["reasons"].get("faithfulness_ctx") or "?") == b]
            basis[b] = {d: {"n": sum(1 for r in sub if r[COL[d]] is not None),
                            "mean": (round(statistics.fmean([r[COL[d]] for r in sub if r[COL[d]] is not None]), 4)
                                     if any(r[COL[d]] is not None for r in sub) else None)}
                        for d in dims}
        a["by_ctx_basis"] = basis

        lat = [r["latency_ms"] for r in rows]
        a["latency_ms"] = {"mean": round(statistics.fmean(lat), 1), "median": statistics.median(lat),
                           "max": max(lat), "total_s": round(sum(lat) / 1000.0, 1)}
        tok = {"prompt": sum(r["tokens"]["prompt"] for r in rows),
               "completion": sum(r["tokens"]["completion"] for r in rows),
               "calls": sum(r["tokens"]["calls"] for r in rows)}
        a["tokens"] = tok
        a["token_total"] = tok["prompt"] + tok["completion"]
        a["error_rows"] = sum(1 for r in rows if r["error"])
        a["error_detail"] = sorted({(r["run"], r["id"], (r["error"] or "")[:60]) for r in rows if r["error"]})
        a["empty_outputs"] = []

        per_row = overall_pass(rows, dims)
        a["overall_pass_rows"] = sum(1 for v in per_row.values() if v["pass"])
        res["arms"][arm] = a

        ga = {}
        for d in dims:
            pr = {}
            for r in rows:
                v = r[COL[d]]
                pr[(r["run"], r["id"], r["run_no"])] = {"pass": (v is not None and v >= 0.5), "dims": []}
            if d == "geval_zh":
                ga[d] = agree(rows, pr, gold, "structure")
                ga[d]["gold_key"] = "structure"
            elif d == "faithfulness":
                ga[d] = agree(rows, pr, gold, "faithfulness")
                ga[d]["gold_key"] = "faithfulness"
            else:
                ga[d] = {"pairs": 0, "agree": 0, "agreement": None, "gold_key": None,
                         "note": "no comparable gold field"}
        # overall vs gold.overall
        pairs = okc = 0
        for r in rows:
            k = (r["run"], r["id"])
            if k not in gold:
                continue
            gv = gold[k].get("overall")
            if gv not in ("合格", "不合格"):
                continue
            pairs += 1
            if per_row[(r["run"], r["id"], r["run_no"])]["pass"] == (gv == "合格"):
                okc += 1
        ga["overall_vs_gold"] = {"pairs": pairs, "agree": okc,
                                 "agreement": round(okc / pairs, 4) if pairs else None}
        res["gold_agreement"][arm] = ga

    txt = json.dumps(res, ensure_ascii=False, indent=1)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(txt)
    print(txt)


if __name__ == "__main__":
    main()
