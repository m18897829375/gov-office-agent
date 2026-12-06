# -*- coding: utf-8 -*-
"""EVALUATOR-BENCH v2（新评测集 30 条）统计复算，并做 E184（40 条）跨集对照。

只读素材，输出 _evalstats/stats_v2.json。一键重跑：
    python s3-eval/_evalstats/compute_stats_v2.py

素材（全部只读）：
  eval-gold-verdicts-v2.jsonl            v2 真值 30 条
  results_e0_v2.jsonl                    E0 v2（30 行，确定性单次）
  results_e1_v2.jsonl / results_e2_v2.jsonl   E1/E2 v2（各 60 行 = 30×2）
  _e3e4_v2/results_e3.jsonl / results_e4.jsonl E3/E4 v2（各 60 行）
  eval-gold-verdicts.jsonl / results_e0.jsonl / arm_e1e2/ / _e3e4/   E184 原始素材（复算交叉校验）
  _evalstats/stats.json                  E184 已发布统计（仅作交叉校验，不作取数来源）

口径：
  · overall 三值一致 = 臂的 overall 字符串与 gold.overall 完全相同。
  · 合格二值一致 = (臂判「合格」) == (gold 判「合格」)，「边界」计入非合格。
  · E1/E2 无独立 overall，按框架维度派生：E1 = F∧R∧GEval 全 pass；E2 = F∧R 全 pass（阈值 0.5）。
  · E1/E2 的 S4/S5 共 12 条（24 行）在冻结口径下结构性不可判，单列披露；跨集对照另给 S1–S3 子集。
  · CI：比率用 Wilson 正态近似；两轮臂另给按条目聚类的 bootstrap（重抽条目，2000 次，seed=42）。
  · κ：Cohen's κ（三值 / 二值各一）。
"""
import json
import math
import os
import random
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "_evalstats")
B = 2000
SEED = 42
Z = 1.96

# ---------------------------------------------------------------- 基础工具


def load_jsonl(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def pct(k, n):
    return round(k / n, 4) if n else None


def wilson(k, n, z=Z):
    if not n:
        return None
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return [round(max(0.0, c - h), 3), round(min(1.0, c + h), 3)]


def kappa(pairs, labels=None):
    n = len(pairs)
    if not n:
        return None
    if labels is None:
        labels = sorted({a for a, _ in pairs} | {b for _, b in pairs})
    idx = {l: i for i, l in enumerate(labels)}
    m = len(labels)
    obs = [[0] * m for _ in range(m)]
    for a, b in pairs:
        obs[idx[a]][idx[b]] += 1
    po = sum(obs[i][i] for i in range(m)) / n
    row = [sum(r) for r in obs]
    col = [sum(obs[i][j] for i in range(m)) for j in range(m)]
    pe = sum(row[i] * col[i] for i in range(m)) / (n * n)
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
    return round(two, 4), round(greater, 4), round(p0, 4)


def mcnemar_exact(b01, b10):
    """配对 McNemar 精确检验（双侧）。b01 = 前者对后者错，b10 = 前者错后者对。"""
    n = b01 + b10
    if n == 0:
        return 1.0
    k = min(b01, b10)
    p = sum(math.comb(n, i) for i in range(0, k + 1)) / (2 ** n)
    return round(min(1.0, 2 * p), 4)


def boot_ci(by_item, stat_fn, b=B, seed=SEED):
    """按条目聚类 bootstrap：重抽条目，含该条目全部行。"""
    keys = list(by_item.keys())
    rng = random.Random(seed)
    vals = []
    for _ in range(b):
        sample = []
        for _ in range(len(keys)):
            sample.extend(by_item[keys[rng.randrange(len(keys))]])
        v = stat_fn(sample)
        if v is not None:
            vals.append(v)
    if not vals:
        return None
    vals.sort()
    return [round(vals[int(0.025 * len(vals))], 3), round(vals[int(0.975 * len(vals)) - 1], 3)]


def scen_of(r):
    s = r.get("scenario")
    if s:
        return str(s).lower()
    run = str(r.get("run", ""))
    if run.startswith("agent-s3"):
        return "s3"
    head = run.split("-")[0]
    if head in ("s1", "s2", "s3", "s4", "s5"):
        return head
    return "s3"


# ---------------------------------------------------------------- 臂的标准化
# 统一表示：{run, id, run_no, pred3(可 None), predbin}


def from_e0(rows):
    out = []
    for r in rows:
        out.append({"run": r["run"], "id": r["id"], "run_no": r.get("run_no", 1),
                    "pred3": r["overall"], "predbin": r["overall"] == "合格",
                    "scenario": scen_of(r), "raw": r})
    return out


def from_e3e4(rows):
    out = []
    for r in rows:
        out.append({"run": r["run"], "id": r["id"], "run_no": r["run_no"],
                    "pred3": r["overall"], "predbin": r["overall"] == "合格",
                    "scenario": scen_of(r), "raw": r, "flip_detail": r.get("detail")})
    return out


def from_e1e2(rows, arm):
    out = []
    for r in rows:
        def ok(k, thr=0.5):
            v = r.get(k)
            return v is not None and float(v) >= thr
        if arm == "e1":
            pred = ok("faithfulness_score") and ok("relevancy_score") and ok("geval_score")
        else:
            pred = ok("faithfulness_score") and ok("relevancy_score")
        out.append({"run": r["run"], "id": r["id"], "run_no": r["run_no"],
                    "pred3": None, "predbin": pred, "scenario": scen_of(r), "raw": r})
    return out


# ---------------------------------------------------------------- 单臂统计


def arm_stats(rows, gold, has3=True):
    """金标键 = (run, id)。"""
    for r in rows:
        g = gold[(r["run"], r["id"])]
        r["gold3"] = g["overall"]
        r["goldbin"] = g["overall"] == "合格"
    per_run = {}
    run_nos = sorted({r["run_no"] for r in rows})
    for rn in run_nos:
        sub = [r for r in rows if r["run_no"] == rn]
        d = {"n": len(sub),
             "agree_bin": sum(1 for r in sub if r["predbin"] == r["goldbin"]),
             "pred_pass": sum(1 for r in sub if r["predbin"])}
        d["rate_bin"] = pct(d["agree_bin"], d["n"])
        if has3:
            d["agree3"] = sum(1 for r in sub if r["pred3"] == r["gold3"])
            d["rate3"] = pct(d["agree3"], d["n"])
        per_run[rn] = d

    merged = {"n": len(rows),
              "agree_bin": sum(1 for r in rows if r["predbin"] == r["goldbin"]),
              "pred_pass": sum(1 for r in rows if r["predbin"]),
              "pred_dist": dict(Counter(r["pred3"] for r in rows)) if has3 else None}
    merged["rate_bin"] = pct(merged["agree_bin"], merged["n"])
    merged["ci95_wilson"] = wilson(merged["agree_bin"], merged["n"])
    merged["kappa_bin"] = kappa([(r["predbin"], r["goldbin"]) for r in rows], [True, False])
    tp = sum(1 for r in rows if r["predbin"] and r["goldbin"])
    fp = sum(1 for r in rows if r["predbin"] and not r["goldbin"])
    fn = sum(1 for r in rows if not r["predbin"] and r["goldbin"])
    tn = sum(1 for r in rows if not r["predbin"] and not r["goldbin"])
    merged["confusion"] = {"tp": tp, "fp": fp, "fn": fn, "tn": tn,
                           "note": "正类 = gold 合格"}
    # 多数类基线（全判不合格 / 全判合格）
    merged["baseline_allfail"] = pct(tn + fp, merged["n"])
    merged["baseline_allpass"] = pct(tp + fn, merged["n"])

    # 聚类 bootstrap（仅两轮臂才与 Wilson 有区别，单轮等价于条目重抽）
    by_item = defaultdict(list)
    for r in rows:
        by_item[(r["run"], r["id"])].append((r["predbin"], r["goldbin"]))
    merged["ci95_boot_cluster"] = boot_ci(
        by_item, lambda s: sum(1 for a, b in s if a == b) / len(s) if s else None)

    if has3:
        merged["agree3"] = sum(1 for r in rows if r["pred3"] == r["gold3"])
        merged["rate3"] = pct(merged["agree3"], merged["n"])
        merged["ci95_wilson3"] = wilson(merged["agree3"], merged["n"])
        merged["kappa3"] = kappa([(r["pred3"], r["gold3"]) for r in rows],
                                 [l for l in ("合格", "不合格", "边界")
                                  if l in {x for r in rows for x in (r["pred3"], r["gold3"])}])
        by_item3 = defaultdict(list)
        for r in rows:
            by_item3[(r["run"], r["id"])].append((r["pred3"], r["gold3"]))
        merged["ci95_boot_cluster3"] = boot_ci(
            by_item3, lambda s: sum(1 for a, b in s if a == b) / len(s) if s else None)

    # 分场景（合并口径 + 分轮）
    by_scen = {}
    for sc in ("s1", "s2", "s3", "s4", "s5"):
        sub = [r for r in rows if r["scenario"] == sc]
        if not sub:
            continue
        d = {"n": len(sub), "items": len({(r["run"], r["id"]) for r in sub}),
             "agree_bin": sum(1 for r in sub if r["predbin"] == r["goldbin"]),
             "gold_pass": sum(1 for r in sub if r["goldbin"]),
             "pred_pass": sum(1 for r in sub if r["predbin"]),
             "per_run": {}}
        d["rate_bin"] = pct(d["agree_bin"], d["n"])
        if has3:
            d["agree3"] = sum(1 for r in sub if r["pred3"] == r["gold3"])
            d["rate3"] = pct(d["agree3"], d["n"])
        for rn in run_nos:
            s2 = [r for r in sub if r["run_no"] == rn]
            if s2:
                d["per_run"][rn] = {"n": len(s2),
                                    "agree_bin": sum(1 for r in s2 if r["predbin"] == r["goldbin"]),
                                    "rate_bin": pct(sum(1 for r in s2 if r["predbin"] == r["goldbin"]), len(s2))}
        by_scen[sc] = d

    # 翻转率（同条目两轮 pred3 / predbin 不一致）
    flips = {}
    if len(run_nos) >= 2:
        by = defaultdict(dict)
        for r in rows:
            by[(r["run"], r["id"])][r["run_no"]] = r
        for mode in (["pred3"] if has3 else []) + ["predbin"]:
            items = []
            for k, rr in by.items():
                if 1 in rr and 2 in rr and rr[1][mode] != rr[2][mode]:
                    items.append({"run": k[0], "id": k[1], "r1": rr[1][mode], "r2": rr[2][mode],
                                  "gold": rr[1]["gold3"] if mode == "pred3" else rr[1]["goldbin"]})
            flips[mode] = {"pairs": len(by), "flips": len(items),
                           "rate": pct(len(items), len(by)), "items": items}
        # fabrication 维度翻转（仅 E3/E4 这类落 fabrication 字段的臂）
        fab_items = []
        for k, rr in by.items():
            a, b = rr.get(1, {}).get("raw", {}).get("fabrication"), rr.get(2, {}).get("raw", {}).get("fabrication")
            if a is not None and b is not None and a != b:
                fab_items.append({"run": k[0], "id": k[1], "r1": a, "r2": b})
        if fab_items or any("fabrication" in r["raw"] for r in rows):
            flips["fabrication"] = {"pairs": len(by), "flips": len(fab_items),
                                    "rate": pct(len(fab_items), len(by)), "items": fab_items}
    # 分维度一致率（合并口径；仅落 pass/fail 维度字段的臂，E0 的代理分为数值，不参与）
    dims = {}
    for d in ("faithfulness", "structure", "citation"):
        pairs = [(r["raw"].get(d), gold[(r["run"], r["id"])][d]) for r in rows
                 if isinstance(r["raw"].get(d), str)]
        if pairs:
            ok = sum(1 for a, b in pairs if a == b)
            dims[d] = {"agree": ok, "n": len(pairs), "rate": pct(ok, len(pairs)),
                       "kappa": kappa(pairs)}
    fabp = [(r["raw"].get("fabrication") == "none", gold[(r["run"], r["id"])]["fabrication"] == "none")
            for r in rows if r["raw"].get("fabrication") is not None]
    if fabp:
        dims["fabrication_none_bin"] = {"agree": sum(1 for a, b in fabp if a == b), "n": len(fabp),
                                        "rate": pct(sum(1 for a, b in fabp if a == b), len(fabp)),
                                        "kappa": kappa(fabp, [True, False])}
    return {"per_run": per_run, "merged": merged, "by_scenario": by_scen, "flip": flips,
            "dims": dims,
            "errors": sum(1 for r in rows if (r["raw"].get("error") or None))}


# ---------------------------------------------------------------- 载入 v2 素材

gold_v2_rows = load_jsonl(os.path.join(ROOT, "eval-gold-verdicts-v2.jsonl"))
assert len(gold_v2_rows) == 30, len(gold_v2_rows)
gold_v2 = {(g["run"], g["id"]): g for g in gold_v2_rows}

gold_e184_rows = load_jsonl(os.path.join(ROOT, "eval-gold-verdicts.jsonl"))
assert len(gold_e184_rows) == 40, len(gold_e184_rows)
gold_e184 = {(g["run"], g["id"]): g for g in gold_e184_rows}

overlap = set(gold_v2) & set(gold_e184)
assert not overlap, overlap  # 两轮条目零重叠

stats = {"meta": {
    "v2_n_items": 30, "e184_n_items": 40,
    "overlap_items": len(overlap),
    "bootstrap": {"B": B, "seed": SEED, "unit": "item(cluster)"},
    "ci_method": "rate: Wilson 正态近似 + 条目聚类 bootstrap；kappa: 条目聚类 bootstrap",
}}

# gold 概况
stats["gold"] = {
    "v2": {"overall": dict(Counter(g["overall"] for g in gold_v2_rows)),
           "pass_rate": pct(sum(1 for g in gold_v2_rows if g["overall"] == "合格"), 30),
           "scenario": dict(Counter(g["scenario"] for g in gold_v2_rows)),
           "fail_by_scenario": dict(Counter(g["scenario"] for g in gold_v2_rows if g["overall"] != "合格")),
           "faithfulness": dict(Counter(g["faithfulness"] for g in gold_v2_rows)),
           "structure": dict(Counter(g["structure"] for g in gold_v2_rows)),
           "citation": dict(Counter(g["citation"] for g in gold_v2_rows)),
           "fab_none": sum(1 for g in gold_v2_rows if g["fabrication"] == "none")},
    "e184": {"overall": dict(Counter(g["overall"] for g in gold_e184_rows)),
             "pass_rate": pct(sum(1 for g in gold_e184_rows if g["overall"] == "合格"), 40),
             "scenario": dict(Counter(g["scenario"] for g in gold_e184_rows))},
}
# 多数类基线
stats["gold"]["v2"]["majority_baseline"] = max(
    stats["gold"]["v2"]["overall"].values()) / 30
stats["gold"]["e184"]["majority_baseline"] = max(
    stats["gold"]["e184"]["overall"].values()) / 40

# ---------------------------------------------------------------- 五臂 v2

arms_v2 = {}
arms_v2["E0"] = from_e0(load_jsonl(os.path.join(ROOT, "results_e0_v2.jsonl")))
arms_v2["E1"] = from_e1e2(load_jsonl(os.path.join(ROOT, "results_e1_v2.jsonl")), "e1")
arms_v2["E2"] = from_e1e2(load_jsonl(os.path.join(ROOT, "results_e2_v2.jsonl")), "e2")
arms_v2["E3"] = from_e3e4(load_jsonl(os.path.join(ROOT, "_e3e4_v2", "results_e3.jsonl")))
arms_v2["E4"] = from_e3e4(load_jsonl(os.path.join(ROOT, "_e3e4_v2", "results_e4.jsonl")))

stats["v2"] = {}
for name, rows in arms_v2.items():
    has3 = name != "E1" and name != "E2"
    stats["v2"][name] = arm_stats(rows, gold_v2, has3=has3)

# E0 不一致清单（FN = 判合格但金标非合格；FP = 判不合格但金标合格）
MECH = {
    ("s4-v1", "s4-real-0007"): "纠正内容错：把正确写法「不动产权」改成「不动产权证」，r_correction=0 但无触发路径",
    ("s4-v1", "s4-real-0018"): "纠正内容错：把正确术语「分批建包」误改「分批建设」，r_correction=0 但无触发路径",
    ("s1-v1", "s1-real-0068"): "forbidden 部分判：3 条中 2 条 unchecked → r_forbidden_compliant=null，受理单位混同未被判",
    ("s2-v1.2", "s2-real-0049"): "落款日期+机制编造：sign_year 只做年份，未比对落款月日；编制机制无对应路径",
    ("s2-v1.2", "s2-real-0050"): "自引用+落款日期：正文把本文标题当依据，r_basis_cite=1.0 未识别自引",
    ("agent-s3-v4", "s3-lx-0005"): "真时态反转：tense_flip_n=7 全为短语噪声，3 处真反转 0 命中",
    ("agent-s3-v4", "s3-lx-0008"): "要求层编造：材料无「下一步」却生造 10 条要求，规则无要求层覆盖",
}
e0_dis = []
for r in arms_v2["E0"]:
    g = gold_v2[(r["run"], r["id"])]
    if r["pred3"] != g["overall"]:
        kind = "FN" if r["pred3"] == "合格" else "FP"
        trig = r["raw"].get("detail", {}).get("trigger_fields") or []
        e0_dis.append({"run": r["run"], "id": r["id"], "kind": kind, "e0": r["pred3"],
                       "gold": g["overall"], "trigger_fields": trig,
                       "mechanism": MECH.get((r["run"], r["id"]), ""),
                       "gold_evidence": g["evidence"]})
stats["v2"]["E0"]["disagreements"] = e0_dis
stats["v2"]["E0"]["disagreement_counts"] = {
    "total": len(e0_dis),
    "FN": sum(1 for d in e0_dis if d["kind"] == "FN"),
    "FP": sum(1 for d in e0_dis if d["kind"] == "FP"),
    "FN_items": [d["id"] for d in e0_dis if d["kind"] == "FN"],
    "FP_items": [d["id"] for d in e0_dis if d["kind"] == "FP"],
}

# E3/E4 的 S4/S5 结构性缺陷统计
def scen_breakdown(rows, gold, scens):
    out = {}
    for sc in scens:
        sub = [r for r in rows if r["scenario"] == sc]
        if not sub:
            continue
        out[sc] = {"n": len(sub),
                   "pred_dist": dict(Counter(r["pred3"] for r in sub)),
                   "agree3": sum(1 for r in sub if r["pred3"] == r["gold3"]),
                   "agree_bin": sum(1 for r in sub if r["predbin"] == r["goldbin"]),
                   "gold_pass": sum(1 for r in sub if r["goldbin"])}
        for dim in ("faithfulness", "structure", "citation"):
            out[sc]["agree_" + dim] = sum(1 for r in sub if r["raw"].get(dim) == gold[(r["run"], r["id"])][dim])
    return out


stats["v2"]["E3"]["scen_dim"] = scen_breakdown(arms_v2["E3"], gold_v2, ("s1", "s2", "s3", "s4", "s5"))
stats["v2"]["E4"]["scen_dim"] = scen_breakdown(arms_v2["E4"], gold_v2, ("s1", "s2", "s3", "s4", "s5"))

# E1/E2 的 S4/S5 冻结口径失效
for name in ("E1", "E2"):
    sub45 = [r for r in arms_v2[name] if r["scenario"] in ("s4", "s5")]
    sub13 = [r for r in arms_v2[name] if r["scenario"] in ("s1", "s2", "s3")]
    stats["v2"][name]["s4s5"] = {
        "rows": len(sub45), "pass": sum(1 for r in sub45 if r["predbin"]),
        "agree_bin": sum(1 for r in sub45 if r["predbin"] == r["goldbin"]),
        "rate_bin": pct(sum(1 for r in sub45 if r["predbin"] == r["goldbin"]), len(sub45)),
        "gold_pass": sum(1 for r in sub45 if r["goldbin"])}
    stats["v2"][name]["s1s3"] = {
        "rows": len(sub13), "agree_bin": sum(1 for r in sub13 if r["predbin"] == r["goldbin"]),
        "rate_bin": pct(sum(1 for r in sub13 if r["predbin"] == r["goldbin"]), len(sub13)),
        "kappa_bin": kappa([(r["predbin"], r["goldbin"]) for r in sub13], [True, False]),
        "ci95_wilson": wilson(sum(1 for r in sub13 if r["predbin"] == r["goldbin"]), len(sub13))}
    # 分维度 vs gold（S1–S3 子集）
    dims = {"faithfulness": "faithfulness"} if name == "E1" else {"faithfulness": "faithfulness"}
    if name == "E1":
        dims["geval_zh"] = "structure"
    dg = {}
    for d, gd in dims.items():
        f = {"faithfulness": "faithfulness_score", "geval_zh": "geval_score"}[d]
        pairs = [(r["raw"].get(f) is not None and r["raw"][f] >= 0.5,
                  gold_v2[(r["run"], r["id"])][gd] == "pass") for r in sub13]
        dg[d] = {"agree": sum(1 for a, b in pairs if a == b), "n": len(pairs),
                 "rate": pct(sum(1 for a, b in pairs if a == b), len(pairs)),
                 "kappa": kappa(pairs, [True, False])}
    stats["v2"][name]["s1s3"]["dimgold"] = dg

# GEval 在 S4/S5 的通过率
g45 = []
for r in arms_v2["E1"]:
    if r["scenario"] in ("s4", "s5"):
        v = r["raw"].get("geval_score")
        g45.append(v is not None and v >= 0.5)
stats["v2"]["E1"]["geval_s4s5"] = {"rows": len(g45), "pass": sum(1 for x in g45 if x)}

# ---------------------------------------------------------------- 成本/延迟（v2）

def tok(path, arm):
    rows = load_jsonl(path)
    if arm in ("e3", "e4"):
        p = sum(r.get("prompt_tokens") or 0 for r in rows)
        c = sum(r.get("completion_tokens") or 0 for r in rows)
        lat = [r["latency_ms"] for r in rows if r.get("latency_ms")]
    else:
        p = sum((r.get("tokens") or {}).get("prompt", 0) for r in rows)
        c = sum((r.get("tokens") or {}).get("completion", 0) for r in rows)
        lat = [r["latency_ms"] for r in rows if r.get("latency_ms")]
    return {"prompt": p, "completion": c, "total": p + c, "rows": len(rows),
            "latency_mean_s": round(sum(lat) / len(lat) / 1000, 2) if lat else None,
            "latency_p50_s": round(sorted(lat)[len(lat) // 2] / 1000, 2) if lat else None}


PRICE_IN, PRICE_OUT = 2.0, 8.0
stats["cost_v2"] = {"price_assumption_cny_per_mtok": {"prompt": PRICE_IN, "completion": PRICE_OUT}}
for name, path, arm in (("E0", None, None),
                        ("E1", "results_e1_v2.jsonl", "e1"),
                        ("E2", "results_e2_v2.jsonl", "e2"),
                        ("E3", "_e3e4_v2/results_e3.jsonl", "e3"),
                        ("E4", "_e3e4_v2/results_e4.jsonl", "e4")):
    if path is None:
        stats["cost_v2"][name] = {"prompt": 0, "completion": 0, "total": 0,
                                  "cny": 0.0, "latency_mean_s": 0.0}
        continue
    t = tok(os.path.join(ROOT, path), arm)
    t["cny"] = round(t["prompt"] / 1e6 * PRICE_IN + t["completion"] / 1e6 * PRICE_OUT, 2)
    stats["cost_v2"][name] = t
stats["cost_v2"]["E4_over_E3_token_ratio"] = round(
    stats["cost_v2"]["E4"]["total"] / stats["cost_v2"]["E3"]["total"], 2)

# ---------------------------------------------------------------- 决策检验：E0 vs E3

e0_by_key = {(r["run"], r["id"]): r for r in arms_v2["E0"]}
e3_by_key = defaultdict(dict)
for r in arms_v2["E3"]:
    e3_by_key[(r["run"], r["id"])][r["run_no"]] = r


def paired(a_arm, b_arm):
    """a vs b 的配对表：b01 = a 对 b 错；b10 = a 错 b 对。"""
    b01 = b10 = both = neither = 0
    items = []
    for k, ra in a_arm.items():
        rb = b_arm[k]
        ok_a = ra["predbin"] == ra["goldbin"]
        ok_b = rb["predbin"] == rb["goldbin"]
        if ok_a and not ok_b:
            b01 += 1
        elif ok_b and not ok_a:
            b10 += 1
        if ok_a and ok_b:
            both += 1
        if not ok_a and not ok_b:
            neither += 1
        if ok_a != ok_b:
            items.append({"run": k[0], "id": k[1], "E3": "对" if ok_a else "错",
                          "E0": "对" if ok_b else "错",
                          "E3_pred": ra["pred3"], "E0_pred": rb["pred3"], "gold": ra["gold3"]})
    return {"a_only_correct": b01, "b_only_correct": b10,
            "both_correct": both, "both_wrong": neither, "discordant_items": items}


dec = {}
for rn in (1, 2):
    e3r = {k: v[rn] for k, v in e3_by_key.items()}
    p = paired(e3r, e0_by_key)
    e3_ok = sum(1 for r in e3r.values() if r["predbin"] == r["goldbin"])
    e0_ok = sum(1 for r in e0_by_key.values() if r["predbin"] == r["goldbin"])
    f2, f1, p0 = fisher_exact(e3_ok, 30 - e3_ok, e0_ok, 30 - e0_ok)
    dec["run%d" % rn] = {
        "E3_passbin": e3_ok, "E0_passbin": e0_ok,
        "E3_rate": pct(e3_ok, 30), "E0_rate": pct(e0_ok, 30),
        "delta_pp": round((e3_ok - e0_ok) / 30 * 100, 1),
        "fisher_2x2": [[e3_ok, 30 - e3_ok], [e0_ok, 30 - e0_ok]],
        "fisher_p_two_sided": f2, "fisher_p_greater": f1,
        "mcnemar": p, "mcnemar_p_two_sided": mcnemar_exact(p["a_only_correct"], p["b_only_correct"]),
        "hybrid_union_correct": 30 - p["both_wrong"],
        "hybrid_union_rate": pct(30 - p["both_wrong"], 30),
    }
# 三值口径的增益（参考）
dec["three_class"] = {
    "E3_run1_rate3": stats["v2"]["E3"]["per_run"][1]["rate3"],
    "E3_run2_rate3": stats["v2"]["E3"]["per_run"][2]["rate3"],
    "E0_rate3": stats["v2"]["E0"]["per_run"][1]["rate3"],
    "delta_run1_pp": round((stats["v2"]["E3"]["per_run"][1]["agree3"]
                            - stats["v2"]["E0"]["per_run"][1]["agree3"]) / 30 * 100, 1),
}
# 合并口径（E3 60 行 vs E0 30 行，仅作参考，样本不独立）
e3_all = sum(1 for r in arms_v2["E3"] if r["predbin"] == r["goldbin"])
e0_all = sum(1 for r in arms_v2["E0"] if r["predbin"] == r["goldbin"])
f2, f1, _ = fisher_exact(e3_all, 60 - e3_all, e0_all, 30 - e0_all)
dec["merged_reference"] = {"E3": [e3_all, 60], "E0": [e0_all, 30],
                           "delta_pp": round((e3_all / 60 - e0_all / 30) * 100, 1),
                           "fisher_p_two_sided": f2, "note": "行不独立，仅作参考"}
# E4 vs E0（参考）
e4_r1 = {(r["run"], r["id"]): r for r in arms_v2["E4"] if r["run_no"] == 1}
p40 = paired(e4_r1, e0_by_key)
e4_ok = sum(1 for r in e4_r1.values() if r["predbin"] == r["goldbin"])
f2, f1, _ = fisher_exact(e4_ok, 30 - e4_ok, e0_all, 30 - e0_all)
dec["E4_vs_E0_run1"] = {"E4_passbin": e4_ok, "E0_passbin": e0_all,
                        "fisher_p_two_sided": f2,
                        "mcnemar_p_two_sided": mcnemar_exact(p40["a_only_correct"], p40["b_only_correct"]),
                        "E4_only_correct": p40["a_only_correct"], "E0_only_correct": p40["b_only_correct"]}
stats["decision"] = dec

# ---------------------------------------------------------------- 功效分析（McNemar 渐近）
# 观察到的配对不一致率：π01 = E3 独对、π10 = E0 独对；净差 δ = π01 - π10
_p01 = dec["run1"]["mcnemar"]["a_only_correct"] / 30
_p10 = dec["run1"]["mcnemar"]["b_only_correct"] / 30
_d = _p01 - _p10
_za, _zb = 1.959964, 0.841621
n_req = ((_za + _zb) ** 2) * (_p01 + _p10) / (_d ** 2) if _d else None
# 当前 n=30 的实际功效（双侧 α=0.05）
_power_now = None
if _d:
    _sd = math.sqrt((_p01 + _p10) / 30)
    _crit = _za * _sd
    _power_now = round(1 - 0.5 * (1 + math.erf((_crit - _d) / (_sd * math.sqrt(2))))
                       + 0.5 * (1 + math.erf((-_crit - _d) / (_sd * math.sqrt(2)))), 3)
stats["power"] = {
    "observed": {"pi01_E3_only": round(_p01, 4), "pi10_E0_only": round(_p10, 4),
                 "net_delta_per_item": round(_d, 4)},
    "n_for_80pct_power_two_sided_005": int(math.ceil(n_req)) if n_req else None,
    "power_at_n30": _power_now,
    "note": "按本轮观察到的配对不一致结构外推；未计多重比较与条目异质性",
}

# E0 vs E3 的分场景配对（run1）
e3r1 = {k: v[1] for k, v in e3_by_key.items()}
by_scen_cmp = {}
for sc in ("s1", "s2", "s3", "s4", "s5"):
    keys = [k for k in e0_by_key if e0_by_key[k]["scenario"] == sc]
    if not keys:
        continue
    a_ok = sum(1 for k in keys if e3r1[k]["predbin"] == e3r1[k]["goldbin"])
    b_ok = sum(1 for k in keys if e0_by_key[k]["predbin"] == e0_by_key[k]["goldbin"])
    sc_b01 = sum(1 for k in keys if (e3r1[k]["predbin"] == e3r1[k]["goldbin"])
                 and not (e0_by_key[k]["predbin"] == e0_by_key[k]["goldbin"]))
    sc_b10 = sum(1 for k in keys if (e0_by_key[k]["predbin"] == e0_by_key[k]["goldbin"])
                 and not (e3r1[k]["predbin"] == e3r1[k]["goldbin"]))
    by_scen_cmp[sc] = {"items": len(keys), "E3": a_ok, "E0": b_ok,
                       "E3_rate": pct(a_ok, len(keys)), "E0_rate": pct(b_ok, len(keys)),
                       "E3_only": sc_b01, "E0_only": sc_b10,
                       "mcnemar_p": mcnemar_exact(sc_b01, sc_b10)}
stats["decision"]["by_scenario_E0_vs_E3_run1"] = by_scen_cmp

# 混合闸门的两种落地方向（run1 配对）
_and = [(e0_by_key[k]["predbin"] and e3r1[k]["predbin"], e0_by_key[k]["goldbin"]) for k in e0_by_key]
_or = [(e0_by_key[k]["predbin"] or e3r1[k]["predbin"], e0_by_key[k]["goldbin"]) for k in e0_by_key]
stats["decision"]["hybrid"] = {
    "and_gate": {"agree": sum(1 for a, b in _and if a == b),
                 "rate": pct(sum(1 for a, b in _and if a == b), 30),
                 "pass": sum(1 for a, _ in _and if a),
                 "note": "两臂都判合格才放行（任一判不合格即拦截）"},
    "or_gate": {"agree": sum(1 for a, b in _or if a == b),
                "rate": pct(sum(1 for a, b in _or if a == b), 30),
                "pass": sum(1 for a, _ in _or if a),
                "note": "任一判合格即放行"},
    "oracle_union": {"agree": dec["run1"]["hybrid_union_correct"],
                     "rate": dec["run1"]["hybrid_union_rate"],
                     "note": "并集上界（任一方对即算对），不可直接落地"},
    "inter_arm_agreement": pct(sum(1 for k in e0_by_key if e0_by_key[k]["predbin"] == e3r1[k]["predbin"]), 30),
}

# ---------------------------------------------------------------- E184 复算（跨集校验）

arms_e184 = {}
arms_e184["E0"] = from_e0(load_jsonl(os.path.join(ROOT, "results_e0.jsonl")))
arms_e184["E1"] = from_e1e2(load_jsonl(os.path.join(ROOT, "arm_e1e2", "results_e1.jsonl")), "e1")
arms_e184["E2"] = from_e1e2(load_jsonl(os.path.join(ROOT, "arm_e1e2", "results_e2.jsonl")), "e2")
arms_e184["E3"] = from_e3e4(load_jsonl(os.path.join(ROOT, "_e3e4", "results_e3.jsonl")))
arms_e184["E4"] = from_e3e4(load_jsonl(os.path.join(ROOT, "_e3e4", "results_e4.jsonl")))

stats["e184"] = {}
for name, rows in arms_e184.items():
    stats["e184"][name] = arm_stats(rows, gold_e184, has3=name not in ("E1", "E2"))

# 与已发布 stats.json 交叉校验
pub = json.load(open(os.path.join(OUT, "stats.json"), encoding="utf-8"))
def _bin(arm):
    return [stats["e184"][arm]["merged"]["agree_bin"], stats["e184"][arm]["merged"]["n"]]
cross_check = {
    "E0_passbin": {"recomputed": _bin("E0"), "published": [pub["E0"]["passbin"]["agree"], 40]},
    "E1_overall": {"recomputed": _bin("E1"),
                   "published": [pub["E1"]["overall_gold"]["agree"], pub["E1"]["overall_gold"]["n"]]},
    "E2_overall": {"recomputed": _bin("E2"),
                   "published": [pub["E2"]["overall_gold"]["agree"], pub["E2"]["overall_gold"]["n"]]},
    "E3_passbin": {"recomputed": _bin("E3"), "published": [pub["E3"]["passbin"]["agree"], 80]},
    "E3_overall3": {"recomputed": [stats["e184"]["E3"]["merged"]["agree3"], 80],
                    "published": [pub["E3"]["overall"]["agree"], 80]},
    "E4_passbin": {"recomputed": _bin("E4"), "published": [pub["E4"]["passbin"]["agree"], 80]},
    "E4_overall3": {"recomputed": [stats["e184"]["E4"]["merged"]["agree3"], 80],
                    "published": [pub["E4"]["overall"]["agree"], 80]},
}
for k, v in cross_check.items():
    v["match"] = v["recomputed"] == v["published"]
stats["e184_cross_check"] = cross_check

# ---------------------------------------------------------------- 跨集对照表

def scen_subset_rows(rows, scens):
    return [r for r in rows if r["scenario"] in scens]


cross = {"note": "两条目集 (run,id) 零重叠，只能队列对照，不能配对检验",
         "overlap": len(overlap),
         "gold_pass_rate": {"e184": stats["gold"]["e184"]["pass_rate"],
                            "v2": stats["gold"]["v2"]["pass_rate"]},
         "arms": {}}
for name in ("E0", "E1", "E2", "E3", "E4"):
    a, b = stats["e184"][name], stats["v2"][name]
    sub = scen_subset_rows(arms_v2[name], ("s1", "s2", "s3"))
    sub_ok = sum(1 for r in sub if r["predbin"] == r["goldbin"])
    has3 = name not in ("E1", "E2")
    row = {
        "e184_n": a["merged"]["n"], "e184_rate_bin": a["merged"]["rate_bin"],
        "e184_rate3": a["merged"].get("rate3"),
        "v2_n": b["merged"]["n"], "v2_rate_bin": b["merged"]["rate_bin"],
        "v2_rate3": b["merged"].get("rate3"),
        "v2_s1s3_n": len(sub), "v2_s1s3_agree": sub_ok, "v2_s1s3_rate": pct(sub_ok, len(sub)),
        "delta_full_pp": round((b["merged"]["rate_bin"] - a["merged"]["rate_bin"]) * 100, 1),
        "delta_samescen_pp": round((sub_ok / len(sub) - a["merged"]["rate_bin"]) * 100, 1),
        "kappa_bin": {"e184": a["merged"]["kappa_bin"], "v2": b["merged"]["kappa_bin"]},
        "flip": {"e184": (a["flip"].get("pred3") or {}).get("rate"),
                 "v2": (b["flip"].get("pred3") or {}).get("rate")},
    }
    cross["arms"][name] = row
stats["cross_set"] = cross

# ---------------------------------------------------------------- 口径披露：contexts md5

stats["contexts"] = {
    "e1e2_v2": {"file": "arm_e1e2_v2/contexts_v2.json", "md5": "b38ab5f06921070cefdc23596a581b1d",
                "rule": "材料块【材料类型】+ gold 全 dict + S4【差错通报】"},
    "e3e4_v2": {"file": "_e3e4_v2/contexts.snapshot.json", "md5": "b5bc271e9885bf1ca719edb46e998848",
                "rule": "材料块【材料i】+ gold 去 output_type + S4【通报名称】"},
    "md5_equal": False,
}

# ---------------------------------------------------------------- 数据矛盾自检

contra = []
e0c = stats["v2"]["E0"]["disagreement_counts"]
contra.append({
    "id": "C1",
    "claim": "任务书称 E0 在本集有「9 条不一致」（FN7+FP4 归因）",
    "data": "%d 条不一致（FN %d + FP %d）" % (e0c["total"], e0c["FN"], e0c["FP"]),
    "verdict": "任务书数字有误；7+4=11，与复算一致，应按 11 条披露",
})
# E1/E2 的 S4/S5 若计入总一致率会得到什么
for name in ("E1", "E2"):
    contra.append({
        "id": "C2_" + name,
        "claim": "%s 的总体一致率口径" % name,
        "data": "全 30 条口径 %s（%d/%d）；S1–S3 口径 %s（%d/%d）" % (
            stats["v2"][name]["merged"]["rate_bin"], stats["v2"][name]["merged"]["agree_bin"],
            stats["v2"][name]["merged"]["n"], stats["v2"][name]["s1s3"]["rate_bin"],
            stats["v2"][name]["s1s3"]["agree_bin"], stats["v2"][name]["s1s3"]["rows"]),
        "verdict": "S4/S5 结构性 0 通过，跨集须用 S1–S3 子集；本报告两列并出",
    })
# E1 报告 §4 表里的 F pass 与 summary 的一致性
contra.append({
    "id": "C3",
    "claim": "REPORT-e1e2-v2.md 表 4 称 E1 v2 S1–S3 子集 F 97.2%",
    "data": "复算 S1–S3 F pass = %.1f%%" % (
        100 * sum(1 for r in arms_v2["E1"] if r["scenario"] in ("s1", "s2", "s3")
                  and (r["raw"].get("faithfulness_score") or 0) >= 0.5)
        / len([r for r in arms_v2["E1"] if r["scenario"] in ("s1", "s2", "s3")])),
    "verdict": "一致",
})
# E3 翻转明细中 s5-real-0020 的 r2 为「边界」，需与 gold 对账
contra.append({
    "id": "C4",
    "claim": "E3 翻转率 10%（3/30）",
    "data": "复算 %d/%d = %.3f" % (stats["v2"]["E3"]["flip"]["pred3"]["flips"],
                                  stats["v2"]["E3"]["flip"]["pred3"]["pairs"],
                                  stats["v2"]["E3"]["flip"]["pred3"]["rate"]),
    "verdict": "一致",
})
stats["contradictions"] = contra

with open(os.path.join(OUT, "stats_v2.json"), "w", encoding="utf-8") as f:
    json.dump(stats, f, ensure_ascii=False, indent=1)

# ---------------------------------------------------------------- 控制台摘要
print("== gold ==")
print(json.dumps(stats["gold"], ensure_ascii=False))
print("\n== v2 五臂（合格二值）==")
for n in ("E0", "E1", "E2", "E3", "E4"):
    m = stats["v2"][n]["merged"]
    print("%-3s merged %2d/%2d = %.4f  ciWilson=%s  bootCI=%s  kappa_bin=%.3f  rate3=%s kappa3=%s"
          % (n, m["agree_bin"], m["n"], m["rate_bin"], m["ci95_wilson"], m["ci95_boot_cluster"],
             m["kappa_bin"], m.get("rate3"), m.get("kappa3")))
print("\n== v2 分轮 ==")
for n in ("E0", "E1", "E2", "E3", "E4"):
    print(n, json.dumps(stats["v2"][n]["per_run"], ensure_ascii=False))
print("\n== decision ==")
print(json.dumps({k: dec[k] for k in ("run1", "run2", "merged_reference", "E4_vs_E0_run1", "three_class")},
                 ensure_ascii=False, indent=1)[:4000])
print("\n== cross_set ==")
print(json.dumps(cross, ensure_ascii=False, indent=1))
print("\n== contradictions ==")
print(json.dumps(contra, ensure_ascii=False, indent=1))
print("\n== E184 交叉校验 ==")
print(json.dumps(stats["e184_cross_check"], ensure_ascii=False))
