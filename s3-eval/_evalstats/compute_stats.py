# -*- coding: utf-8 -*-
"""EVALUATOR-BENCH 统计复算（只读素材，输出 stats.json）。
所有数字均从 s3-eval/ 下素材文件复算，供 EVALUATOR-BENCH-REPORT.md 引用。
"""
import json
import math
import os
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "_evalstats")
GOLD_PATH = os.path.join(ROOT, "eval-gold-verdicts.jsonl")


def load_jsonl(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def wilson(k, n, z=1.96):
    if not n:
        return None
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return [round(max(0.0, c - h), 3), round(min(1.0, c + h), 3)]


def kappa(pairs, labels):
    n = len(pairs)
    if not n:
        return None
    idx = {l: i for i, l in enumerate(labels)}
    obs = [[0] * len(labels) for _ in labels]
    for a, b in pairs:
        obs[idx[a]][idx[b]] += 1
    po = sum(obs[i][i] for i in range(len(labels))) / n
    row = [sum(r) for r in obs]
    col = [sum(obs[i][j] for i in range(len(labels))) for j in range(len(labels))]
    pe = sum(row[i] * col[i] for i in range(len(labels))) / (n * n)
    return round((po - pe) / (1 - pe), 3) if pe < 1 else 1.0


def fisher_exact(a, b, c, d):
    """2x2 = [[a,b],[c,d]]；返回 (双侧 p, 单侧 greater p)。"""
    r1, r2, c1 = a + b, c + d, a + c
    n = r1 + r2

    def prob(x):
        return math.comb(c1, x) * math.comb(n - c1, r1 - x) / math.comb(n, r1)

    lo, hi = max(0, r1 - (n - c1)), min(r1, c1)
    p0 = prob(a)
    two = sum(prob(x) for x in range(lo, hi + 1) if prob(x) <= p0 + 1e-12)
    greater = sum(prob(x) for x in range(a, hi + 1))
    return round(two, 4), round(greater, 4)


def mcnemar_exact(b01, b10):
    """配对 McNemar 精确检验（双侧）。b01 = 前者对后者错，b10 = 前者错后者对。"""
    n = b01 + b10
    if n == 0:
        return 1.0
    k = min(b01, b10)
    p = sum(math.comb(n, i) for i in range(0, k + 1)) / (2 ** n)
    return round(min(1.0, 2 * p), 4)


def scenario_of(run):
    if str(run).startswith("s1"):
        return "s1"
    if str(run).startswith("s2"):
        return "s2"
    return "s3"


gold_rows = load_jsonl(GOLD_PATH)
gold = {(g["run"], g["id"]): g for g in gold_rows}
assert len(gold_rows) == 40

stats = {}
stats["gold"] = {
    "n": len(gold_rows),
    "overall": dict(Counter(g["overall"] for g in gold_rows)),
    "scenario": dict(Counter(g["scenario"] for g in gold_rows)),
    "faithfulness": dict(Counter(g["faithfulness"] for g in gold_rows)),
    "structure": dict(Counter(g["structure"] for g in gold_rows)),
    "citation": dict(Counter(g["citation"] for g in gold_rows)),
    "fab_none": sum(1 for g in gold_rows if g["fabrication"] == "none"),
}

# ---------------- E0 ----------------
e0 = load_jsonl(os.path.join(ROOT, "results_e0.jsonl"))
assert len(e0) == 40
e0_overall = [(r["overall"], gold[(r["run"], r["id"])]["overall"]) for r in e0]
e0_ok3 = sum(1 for a, b in e0_overall if a == b)
e0_okbin = sum(1 for a, b in e0_overall if (a == "合格") == (b == "合格"))
e0_fab = [(r["fabrication"] == "none", gold[(r["run"], r["id"])]["fabrication"] == "none") for r in e0]
e0_fab_agree = sum(1 for a, b in e0_fab if a == b)

e0_by_scen = {}
for sc in ("s1", "s2", "s3"):
    sub = [(r["overall"], gold[(r["run"], r["id"])]["overall"]) for r in e0 if scenario_of(r["run"]) == sc]
    e0_by_scen[sc] = {"agree3": sum(1 for a, b in sub if a == b), "n": len(sub),
                      "agree_bin": sum(1 for a, b in sub if (a == "合格") == (b == "合格"))}

# 维度代理口径（仅在有对应规则判定的条目上）
e0_f = []
e0_c = []
e0_s = []
for r in e0:
    g = gold[(r["run"], r["id"])]
    sc = scenario_of(r["run"])
    if sc == "s1":
        e0_f.append(((r["faithfulness"] or 0) >= 0.5, g["faithfulness"] == "pass"))
        e0_c.append((not r["detail"].get("ghost", False), g["citation"] == "pass"))
    elif sc == "s2":
        pred = not (r["detail"].get("pcode") or r["detail"].get("ghost"))
        e0_c.append((pred, g["citation"] == "pass"))
        e0_s.append(((r["detail"].get("r_elem") or 0) >= 0.8, g["structure"] == "pass"))
stats["E0"] = {
    "n": 40,
    "overall3": {"agree": e0_ok3, "rate": round(e0_ok3 / 40, 4), "ci95": wilson(e0_ok3, 40)},
    "passbin": {"agree": e0_okbin, "rate": round(e0_okbin / 40, 4), "ci95": wilson(e0_okbin, 40)},
    "kappa3": kappa(e0_overall, ["合格", "不合格", "边界"]),
    "kappa_passbin": kappa([(a == "合格", b == "合格") for a, b in e0_overall], [True, False]),
    "by_scenario": e0_by_scen,
    "dim_proxy": {
        "faithfulness_s1": {"agree": sum(1 for a, b in e0_f if a == b), "n": len(e0_f)},
        "citation_s1s2": {"agree": sum(1 for a, b in e0_c if a == b), "n": len(e0_c)},
        "structure_s2": {"agree": sum(1 for a, b in e0_s if a == b), "n": len(e0_s)},
        "fab_none_all": {"agree": e0_fab_agree, "n": 40},
    },
    "dist": dict(Counter(r["overall"] for r in e0)),
    "disagreements": [
        {"id": r["id"], "run": r["run"], "e0": r["overall"], "gold": gold[(r["run"], r["id"])]["overall"],
         "detail": r["detail"], "gold_evidence": gold[(r["run"], r["id"])]["evidence"]}
        for r in e0 if r["overall"] != gold[(r["run"], r["id"])]["overall"]
    ],
}

# ---------------- E0 映射 v1 复现（去掉 r_num<0.8 与 r10 两路） ----------------
def load_group(path):
    out = {}
    for o in load_jsonl(path):
        out[(o["id"], o.get("group"))] = o
    return out


def e0_replay(include_num, include_dl):
    s1 = load_group(os.path.join(ROOT, "agent-score-s1-v2.jsonl"))
    s2v1 = load_group(os.path.join(ROOT, "agent-score-s2-v2.jsonl"))
    s2v11 = load_group(os.path.join(ROOT, "agent-score-s2-v1.1.jsonl"))
    s3 = load_group(os.path.join(ROOT, "agent-score-v5.jsonl"))
    run2grp = {"agent-s3-v1": "a", "agent-s3-v2": "b", "agent-s3-v3": "c", "agent-s3-v4": "d"}
    ok = 0
    for g in gold_rows:
        i, run = g["id"], g["run"]
        if run == "s1-v1":
            r = next(v for k, v in s1.items() if k[0] == i)
            num = r.get("r_num_traceable")
            bad = (r.get("r_forbidden_compliant") is False) or (r.get("refusal_correct") is False) \
                or bool(r.get("ghost_citations")) or (include_num and num is not None and num < 0.8)
            pred = "不合格" if bad else "合格"
        elif run in ("s2-v1", "s2-v1.1"):
            tbl = s2v1 if run == "s2-v1" else s2v11
            r = next(v for k, v in tbl.items() if k[0] == i)
            num = r.get("r_num")
            elem = r.get("r_elem")
            bad = bool(r.get("r_pcode_fabricated")) or bool(r.get("ghost_citations")) \
                or bool(r.get("title_body_mismatch")) or (r.get("hard_check_pass") is False) \
                or (elem is not None and elem < 0.8) or (include_num and num is not None and num < 0.8)
            pred = "不合格" if bad else "合格"
        else:
            r = s3[(i, run2grp[run])]
            rc = r.get("run_class")
            bad = bool(r.get("r5_ghost_orgs")) or bool(r.get("r5b_generic_loss")) \
                or bool(r.get("accountability_fail")) or (include_dl and bool(r.get("r10_deadline_ghost"))) \
                or r.get("out_chars", 1) == 0 or (rc not in (None, "ok", "unknown"))
            pred = "不合格" if bad else ("边界" if r.get("transcribe_suspect") else "合格")
        ok += pred == g["overall"]
    return ok


stats["E0"]["replay"] = {
    "v2_with_num_and_r10": e0_replay(True, True),
    "v1_without_num_and_r10": e0_replay(False, False),
}

stats["E0"]["disagreement_kinds"] = {
    "false_positive": [d["id"] + "@" + d["run"] for d in stats["E0"]["disagreements"]
                       if d["e0"] == "不合格" and d["gold"] in ("合格", "边界")],
    "miss": [d["id"] + "@" + d["run"] for d in stats["E0"]["disagreements"]
             if d["e0"] == "合格" and d["gold"] in ("不合格", "边界")],
}

# ---------------- E1 / E2 ----------------
def arm_e1e2(path, arm):
    rows = load_jsonl(path)
    by = defaultdict(dict)
    for r in rows:
        by[(r["run"], r["id"])][r["run_no"]] = r
    def score(r, k):
        v = r.get(k)
        return None if v is None else float(v)
    def passd(r, k):
        v = score(r, k)
        return None if v is None else v >= 0.5
    out = {"n_rows": len(rows), "n_pairs": len(by)}
    # per-dimension pass counts and flip
    dims = ["faithfulness", "relevancy", "geval"] if arm == "e1" else ["faithfulness", "relevancy"]
    field = {"faithfulness": "faithfulness_score", "relevancy": "relevancy_score", "geval": "geval_score"}
    dimstat = {}
    for d in dims:
        vals = [passd(r, field[d]) for r in rows]
        scored = [v for v in vals if v is not None]
        flips = 0
        pairs = 0
        for k, rr in by.items():
            if 1 in rr and 2 in rr:
                a, b = passd(rr[1], field[d]), passd(rr[2], field[d])
                if a is not None and b is not None:
                    pairs += 1
                    flips += a != b
        dimstat[d] = {"scored": len(scored), "pass": sum(1 for v in scored if v),
                      "pass_rate": round(sum(1 for v in scored if v) / len(scored), 4) if scored else None,
                      "flips": flips, "pairs": pairs,
                      "flip_rate": round(flips / pairs, 4) if pairs else None}
    # overall = all dims pass（None 记 fail）
    total_flips = sum(dimstat[d]["flips"] for d in dims)
    total_pairs = sum(dimstat[d]["pairs"] for d in dims)
    gate = ["faithfulness", "relevancy", "geval"] if arm == "e1" else ["faithfulness", "relevancy"]
    def overall_pass(r):
        return all(passd(r, field[d]) is True for d in gate)
    ov = [overall_pass(r) for r in rows]
    ov_gold = []
    ov_flip = 0
    ov_pairs = 0
    ov_by_scen = {}
    for k, rr in by.items():
        g = gold.get(k)
        if not g:
            continue
        for rn in (1, 2):
            if rn in rr:
                ov_gold.append((overall_pass(rr[rn]), g["overall"] == "合格"))
        if 1 in rr and 2 in rr:
            ov_pairs += 1
            ov_flip += overall_pass(rr[1]) != overall_pass(rr[2])
    for sc in ("s1", "s2", "s3"):
        sub = [(overall_pass(r), gold[(r["run"], r["id"])]["overall"] == "合格")
               for r in rows if scenario_of(r["run"]) == sc]
        ov_by_scen[sc] = {"agree": sum(1 for a, b in sub if a == b), "n": len(sub)}
    # dimension-vs-gold
    dimgold = {}
    if arm == "e1":
        mapping = {"faithfulness": "faithfulness", "geval": "structure"}
    else:
        mapping = {"faithfulness": "faithfulness"}
    for d, gd in mapping.items():
        pairs = []
        for r in rows:
            g = gold.get((r["run"], r["id"]))
            v = passd(r, field[d])
            if g is not None and v is not None:
                pairs.append((v, g[gd] == "pass"))
        dimgold[d] = {"agree": sum(1 for a, b in pairs if a == b), "n": len(pairs),
                      "rate": round(sum(1 for a, b in pairs if a == b) / len(pairs), 4) if pairs else None,
                      "kappa": kappa(pairs, [True, False])}
    lat = [r["latency_ms"] for r in rows]
    tok = sum((r.get("tokens") or {}).get("prompt", 0) + (r.get("tokens") or {}).get("completion", 0) for r in rows)
    calls = sum((r.get("tokens") or {}).get("calls", 0) for r in rows)
    out.update({
        "dims": dimstat, "overall_pass": sum(ov), "overall_pass_rate": round(sum(ov) / len(ov), 4),
        "overall_gold": {"agree": sum(1 for a, b in ov_gold if a == b), "n": len(ov_gold),
                         "rate": round(sum(1 for a, b in ov_gold if a == b) / len(ov_gold), 4)},
        "overall_by_scenario": ov_by_scen,
        "overall_kappa": kappa(ov_gold, [True, False]),
        "overall_flips": ov_flip, "overall_pairs": ov_pairs,
        "flip_total": {"flips": total_flips, "pairs": total_pairs,
                       "rate": round(total_flips / total_pairs, 4) if total_pairs else None},
        "dimgold": dimgold,
        "latency_mean_s": round(sum(lat) / len(lat) / 1000, 2),
        "latency_p50_s": round(sorted(lat)[len(lat) // 2] / 1000, 2),
        "latency_max_s": round(max(lat) / 1000, 2),
        "tokens": tok, "calls": calls,
        "errors": sum(1 for r in rows if r.get("error")),
    })
    return out


stats["E1"] = arm_e1e2(os.path.join(ROOT, "arm_e1e2", "results_e1.jsonl"), "e1")
stats["E2"] = arm_e1e2(os.path.join(ROOT, "arm_e1e2", "results_e2.jsonl"), "e2")

# ---------------- E3 / E4 ----------------
def arm_e3e4(path, arm):
    rows = load_jsonl(path)
    assert len(rows) == 80, len(rows)
    dims = ["overall", "faithfulness", "structure", "citation"]
    res = {"n_rows": len(rows)}
    for d in dims:
        pairs = [(r[d], gold[(r["run"], r["id"])][d]) for r in rows]
        agree = sum(1 for a, b in pairs if a == b)
        # 二值：overall 用「合格 vs 非合格」
        binpairs = [((r["overall"] == "合格"), (gold[(r["run"], r["id"])]["overall"] == "合格")) for r in rows]
        res[d] = {"agree": agree, "n": len(pairs), "rate": round(agree / len(pairs), 4),
                  "ci95": wilson(agree, len(pairs)), "kappa": kappa(pairs, sorted({a for a, _ in pairs} | {b for _, b in pairs}))}
    res["passbin"] = {"agree": sum(1 for a, b in binpairs if a == b), "n": 80,
                      "rate": round(sum(1 for a, b in binpairs if a == b) / 80, 4),
                      "ci95": wilson(sum(1 for a, b in binpairs if a == b), 80),
                      "kappa": kappa(binpairs, [True, False])}
    res["fab_none"] = {"agree": sum(1 for r in rows if (r["fabrication"] == "none") == (gold[(r["run"], r["id"])]["fabrication"] == "none"))}
    res["fab_none"]["n"] = 80
    res["fab_none"]["rate"] = round(res["fab_none"]["agree"] / 80, 4)
    # per run
    per_run = {}
    for rn in (1, 2):
        sub = [r for r in rows if r["run_no"] == rn]
        per_run[rn] = {}
        for d in dims:
            a = sum(1 for r in sub if r[d] == gold[(r["run"], r["id"])][d])
            per_run[rn][d] = a
        per_run[rn]["passbin"] = sum(1 for r in sub if (r["overall"] == "合格") == (gold[(r["run"], r["id"])]["overall"] == "合格"))
    res["per_run_agree"] = per_run
    # per scenario
    scen = {}
    for sc in ("s1", "s2", "s3"):
        sub = [r for r in rows if scenario_of(r["run"]) == sc]
        scen[sc] = {
            "n": len(sub),
            "overall3": sum(1 for r in sub if r["overall"] == gold[(r["run"], r["id"])]["overall"]),
            "passbin": sum(1 for r in sub if (r["overall"] == "合格") == (gold[(r["run"], r["id"])]["overall"] == "合格")),
            "faithfulness": sum(1 for r in sub if r["faithfulness"] == gold[(r["run"], r["id"])]["faithfulness"]),
            "structure": sum(1 for r in sub if r["structure"] == gold[(r["run"], r["id"])]["structure"]),
            "citation": sum(1 for r in sub if r["citation"] == gold[(r["run"], r["id"])]["citation"]),
            "fab_none": sum(1 for r in sub if (r["fabrication"] == "none") == (gold[(r["run"], r["id"])]["fabrication"] == "none")),
        }
    res["by_scenario"] = scen
    scen_run = {}
    for rn in (1, 2):
        sub = [r for r in rows if r["run_no"] == rn]
        scen_run[rn] = {sc: {"n": len([r for r in sub if scenario_of(r["run"]) == sc]),
                             "overall3": sum(1 for r in sub if scenario_of(r["run"]) == sc and r["overall"] == gold[(r["run"], r["id"])]["overall"]),
                             "passbin": sum(1 for r in sub if scenario_of(r["run"]) == sc and (r["overall"] == "合格") == (gold[(r["run"], r["id"])]["overall"] == "合格"))}
                         for sc in ("s1", "s2", "s3")}
    res["by_scenario_run"] = scen_run
    # flip
    by = defaultdict(dict)
    for r in rows:
        by[(r["run"], r["id"])][r["run_no"]] = r
    flip = {}
    for d in dims + ["fabrication"]:
        items = []
        for k, rr in by.items():
            if 1 in rr and 2 in rr and rr[1][d] != rr[2][d]:
                g = gold[k]
                items.append({"id": k[1], "run": k[0], "r1": rr[1][d], "r2": rr[2][d],
                              "gold": g[d] if d != "fabrication" else g["fabrication"]})
        flip[d] = {"flips": len(items), "pairs": len(by), "rate": round(len(items) / len(by), 4),
                   "items": items,
                   "wrong_side": sum(1 for it in items
                                     if (it["r1"] != it["gold"]) != (it["r2"] != it["gold"]))}
    res["flip"] = flip
    lat = [r["latency_ms"] for r in rows]
    res["latency_mean_s"] = round(sum(lat) / len(lat) / 1000, 2)
    res["latency_p50_s"] = round(sorted(lat)[len(lat) // 2] / 1000, 2)
    res["latency_max_s"] = round(max(lat) / 1000, 2)
    res["prompt_tokens"] = sum(r["prompt_tokens"] for r in rows)
    res["completion_tokens"] = sum(r["completion_tokens"] for r in rows)
    res["tokens"] = res["prompt_tokens"] + res["completion_tokens"]
    res["errors"] = sum(1 for r in rows if r.get("error"))
    res["overall_dist"] = dict(Counter(r["overall"] for r in rows))
    if arm == "e4":
        res["claim_calls"] = sum(r["detail"]["n_claims"] for r in rows)
        res["avg_claims"] = round(sum(r["detail"]["n_claims"] for r in rows) / len(rows), 1)
        res["avg_supported"] = round(sum(r["detail"]["n_supported"] for r in rows) / len(rows), 1)
        res["avg_contradicted"] = round(sum(r["detail"]["n_contradicted"] for r in rows) / len(rows), 1)
        res["degenerate"] = sum(1 for r in rows if r["detail"].get("degenerate"))
    return res


stats["E3"] = arm_e3e4(os.path.join(ROOT, "_e3e4", "results_e3.jsonl"), "e3")
stats["E4"] = arm_e3e4(os.path.join(ROOT, "_e3e4", "results_e4.jsonl"), "e4")

# ---------------- 决策检验 ----------------
# E3 run1 二值 32/40 vs E0 31/40（独立样本 Fisher，按要求口径）
e3_run1_passbin = stats["E3"]["per_run_agree"][1]["passbin"]
e3_run2_passbin = stats["E3"]["per_run_agree"][2]["passbin"]
f_two, f_one = fisher_exact(e3_run1_passbin, 40 - e3_run1_passbin, e0_okbin, 40 - e0_okbin)
# 配对 McNemar（同一 40 条，E3 run1 vs E0）
e3r1 = {(r["run"], r["id"]): r for r in load_jsonl(os.path.join(ROOT, "_e3e4", "results_e3.jsonl")) if r["run_no"] == 1}
b01 = b10 = 0
for r in e0:
    k = (r["run"], r["id"])
    a = e3r1[k]["overall"] == "合格"
    b = r["overall"] == "合格"
    ga = gold[k]["overall"] == "合格"
    if a == ga and b != ga:
        b01 += 1
    elif a != ga and b == ga:
        b10 += 1
stats["decision"] = {
    "E3_run1_passbin": e3_run1_passbin, "E3_run2_passbin": e3_run2_passbin,
    "E0_passbin": e0_okbin,
    "delta_pp": round((e3_run1_passbin - e0_okbin) / 40 * 100, 1),
    "fisher_2x2": [[e3_run1_passbin, 40 - e3_run1_passbin], [e0_okbin, 40 - e0_okbin]],
    "fisher_p_two_sided": f_two, "fisher_p_greater": f_one,
    "mcnemar_discordant": {"e3_only_correct": b01, "e0_only_correct": b10},
    "mcnemar_p_two_sided": mcnemar_exact(b01, b10),
    "E3_flip_rate": stats["E3"]["flip"]["overall"]["rate"],
    "E4_token_ratio_vs_E3": round(stats["E4"]["tokens"] / stats["E3"]["tokens"], 2),
}

# 成本粗估（假设 ￥2/M prompt、￥8/M completion，仅作量级参考）
PRICE_IN, PRICE_OUT = 2.0, 8.0


def cost(p, c):
    return round(p / 1e6 * PRICE_IN + c / 1e6 * PRICE_OUT, 2)


stats["cost"] = {
    "price_assumption_cny_per_mtok": {"prompt": PRICE_IN, "completion": PRICE_OUT},
    "E1": cost(stats["E1"]["tokens"] and sum((r.get("tokens") or {}).get("prompt", 0) for r in load_jsonl(os.path.join(ROOT, "arm_e1e2", "results_e1.jsonl"))),
               sum((r.get("tokens") or {}).get("completion", 0) for r in load_jsonl(os.path.join(ROOT, "arm_e1e2", "results_e1.jsonl")))),
    "E2": cost(sum((r.get("tokens") or {}).get("prompt", 0) for r in load_jsonl(os.path.join(ROOT, "arm_e1e2", "results_e2.jsonl"))),
               sum((r.get("tokens") or {}).get("completion", 0) for r in load_jsonl(os.path.join(ROOT, "arm_e1e2", "results_e2.jsonl")))),
    "E3": cost(stats["E3"]["prompt_tokens"], stats["E3"]["completion_tokens"]),
    "E4": cost(stats["E4"]["prompt_tokens"], stats["E4"]["completion_tokens"]),
}
stats["cost"]["total"] = round(sum(stats["cost"][k] for k in ("E1", "E2", "E3", "E4")), 2)

# 报告一致性核查（REPORT-e1e2.md 的声称 vs 复算）
stats["audit_vs_report"] = {
    "e1_report_faith_gold": "35/80",
    "e1_recomputed_faith_gold": stats["E1"]["dimgold"]["faithfulness"],
    "e1_report_geval_structure": "55/80",
    "e1_recomputed_geval_structure": stats["E1"]["dimgold"]["geval"],
    "e1_report_overall": "45/80 = 56.3%",
    "e1_recomputed_overall": stats["E1"]["overall_gold"],
    "e2_report_overall": "56/80 = 70.0%（F∧R 全 pass）",
    "e2_recomputed_overall": stats["E2"]["overall_gold"],
    "e2_faith_pass": stats["E2"]["dims"]["faithfulness"]["pass"],
}
# E2「56/80」可复现性排查：换 6 种口径看能否得到 56
_e2rows = load_jsonl(os.path.join(ROOT, "arm_e1e2", "results_e2.jsonl"))


def _e2_variants():
    defs = {
        "F>=.5_且_R>=.5": lambda r: (r["faithfulness_score"] is not None and r["faithfulness_score"] >= .5)
        and (r["relevancy_score"] or 0) >= .5,
        "F>=.3_且_R>=.5": lambda r: (r["faithfulness_score"] is not None and r["faithfulness_score"] >= .3)
        and (r["relevancy_score"] or 0) >= .5,
        "均值>=.5": lambda r: ((r["faithfulness_score"] or 0) + (r["relevancy_score"] or 0)) / 2 >= .5,
        "F或R": lambda r: (r["faithfulness_score"] or 0) >= .5 or (r["relevancy_score"] or 0) >= .5,
        "仅R": lambda r: (r["relevancy_score"] or 0) >= .5,
        "仅F": lambda r: r["faithfulness_score"] is not None and r["faithfulness_score"] >= .5,
    }
    out = {}
    for name, fn in defs.items():
        pred = [fn(r) for r in _e2rows]
        out[name] = {
            "pass": sum(pred),
            "agree_with_gold": sum(1 for r, p in zip(_e2rows, pred)
                                   if p == (gold[(r["run"], r["id"])]["overall"] == "合格")),
        }
    return out


stats["audit_vs_report"]["e2_variants"] = _e2_variants()
# analyze.py 原口径复现：E2 overall 要求 F∧R∧context_precision 三者全部非空
# （CP 78/80 行为 null → 一律判 fail）
_e2pred = []
for _r in _e2rows:
    _vals = [_r.get(k) for k in ("faithfulness_score", "relevancy_score", "context_precision")]
    _e2pred.append(all(v is not None and v >= 0.5 for v in _vals))
_e2agree = sum(1 for _r, _p in zip(_e2rows, _e2pred)
               if _p == (gold[(_r["run"], _r["id"])]["overall"] == "合格"))
_p = sum(_e2pred) / len(_e2pred)
_b = sum(1 for _r in _e2rows if gold[(_r["run"], _r["id"])]["overall"] == "合格") / len(_e2rows)
_pe = _p * _b + (1 - _p) * (1 - _b)
stats["audit_vs_report"]["e2_analyze_py_def"] = {
    "pred_pass": sum(_e2pred), "agree": _e2agree, "rate": round(_e2agree / len(_e2rows), 4),
    "kappa": round(((_e2agree / len(_e2rows)) - _pe) / (1 - _pe), 3),
    "note": "pred_pass=0：context_precision 缺失即判 fail，等价于「全判不合格」的多数类基线",
}

with open(os.path.join(OUT, "stats.json"), "w", encoding="utf-8") as f:
    json.dump(stats, f, ensure_ascii=False, indent=1)

print(json.dumps({k: stats[k] for k in ("E0", "decision", "cost", "audit_vs_report")},
                 ensure_ascii=False, indent=1)[:6000])
print("\nE3 passbin", stats["E3"]["per_run_agree"], "\nE4 passbin", stats["E4"]["per_run_agree"])
print("E1", stats["E1"]["overall_gold"], stats["E1"]["overall_pass"], stats["E1"]["dims"])
print("E2", stats["E2"]["overall_gold"], stats["E2"]["overall_pass"], stats["E2"]["dims"])
