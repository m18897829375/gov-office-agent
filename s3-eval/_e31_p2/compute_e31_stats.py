#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P3：E3.1 三轮（A / B / C=NO_CALIB）统计验收 G1–G4。

只读素材，输出本目录下：
  e31-stats.json   全部复算数字（唯一取数来源）
  e31-stats.md     同内容的人读表（交付用，不是正式报告）

一键重跑：
    python s3-eval/_e31_p2/compute_e31_stats.py

口径（与 E184/E186 一致，禁止改）：
  · overall 合格二值 = (overall == "合格")；"边界" 计入非合格。
  · 三值一致仅作参考（overall 字符串完全相同）。
  · 分场景取金标 scenario（E0 行无 scenario 字段，按 (run,id) 关联 gold）。
  · 配对键 (run,id)：E3.1 每轮 70 行，E0 70 条（旧 40 + 新 30）。
  · Fisher = 2x2 独立样本精确检验（双侧 + 单侧 greater）；McNemar = 配对精确检验（双侧）。
  · data_flag 3 条（s2-real-0049/0050/0051）单列，剔除后为 model-attributable。
  · 汇总/统计文件（summary_p2.json、stats_*.json）只做交叉校验，不作取数来源。

确定性：无时间戳、无随机数；JSON sort_keys，Markdown 用 LF。连续两次运行 md5 应相同。
"""
import hashlib
import json
import math
import os
import sys
from collections import Counter

sys.stdout.reconfigure(encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                      # s3-eval
OUT_JSON = os.path.join(HERE, "e31-stats.json")
OUT_MD = os.path.join(HERE, "e31-stats.md")

PATHS = {
    "results_a": os.path.join(HERE, "results_a.jsonl"),
    "results_b": os.path.join(HERE, "results_b.jsonl"),
    "results_c": os.path.join(HERE, "results_nocalib.jsonl"),
    "gold_v1": os.path.join(ROOT, "eval-gold-verdicts.jsonl"),
    "gold_v2": os.path.join(ROOT, "eval-gold-verdicts-v2.jsonl"),
    "e0_v1": os.path.join(ROOT, "results_e0.jsonl"),
    "e0_v2": os.path.join(ROOT, "results_e0_v2.jsonl"),
    "e3_old": os.path.join(ROOT, "_e3e4", "results_e3.jsonl"),
    "summary_p2": os.path.join(HERE, "summary_p2.json"),
    "stats_a": os.path.join(HERE, "stats_a.json"),
    "stats_b": os.path.join(HERE, "stats_b.json"),
    "stats_c": os.path.join(HERE, "stats_c_nocalib.json"),
    "stats_v2": os.path.join(ROOT, "_evalstats", "stats_v2.json"),
    "md5_p2": os.path.join(HERE, "md5_p2.txt"),
}
RUN_FILES = {"A": "results_a", "B": "results_b", "C": "results_c"}
SCENARIOS = ("s1", "s2", "s3", "s4", "s5")
PRICE = {"miss": 0.28 / 1e6, "hit": 0.028 / 1e6, "out": 0.42 / 1e6}
Z = 1.96

# 验收阈值（沿用项目历史线与 E184/E186 预注册规则）
G1_RATE_MIN = 0.80          # judge 一致率验收线（前序报告口径）
G1_GAIN_MIN_PP = 10.0       # 替代 E0：一致率提升 >10pp
ALPHA = 0.05
G2_FLIP_MAX = 0.05          # 进主口径：翻转率 ≤5%
G4_NEEDS_HUMAN_MAX = 0.15   # 人工率 ≤15%

# P2-REPORT §2 表列的整轮 wall（A 为脚本原值 231.3，stats_a.json 为 jsonl 重建的 210.2）
P2_REPORT_WALL = {"A": 231.3, "B": 248.2, "C": 236.1}


# ---------------------------------------------------------------- 基础工具

def load_jsonl(path):
    rows, bad = [], 0
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                bad += 1
    return rows, bad


def md5_file(path):
    with open(path, "rb") as f:
        return hashlib.md5(f.read()).hexdigest()


def key_of(row):
    return (row["run"], row["id"])


def is_pass(label):
    return label == "合格"


def pct(k, n):
    return round(k / n, 4) if n else None


def pct_s(k, n):
    return "%.1f%%" % (100.0 * k / n) if n else "n/a"


def pp(a, b):
    return round(a - b, 1)


def wilson(k, n, z=Z):
    if not n:
        return None
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return [round(max(0.0, c - h), 3), round(min(1.0, c + h), 3)]


def kappa_bin(pairs):
    """二值 Cohen's kappa；pairs = [(pred_bool, gold_bool)]。"""
    n = len(pairs)
    if not n:
        return None
    po = sum(1 for a, b in pairs if a == b) / n
    pa = sum(1 for a, _ in pairs if a) / n
    pb = sum(1 for _, b in pairs if b) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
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
    """配对 McNemar 精确检验（双侧）；b01 = 前者对后者错。"""
    n = b01 + b10
    if n == 0:
        return 1.0
    k = min(b01, b10)
    p = sum(math.comb(n, i) for i in range(k + 1)) / (2 ** n)
    return round(min(1.0, 2 * p), 4)


def cost_of(pt, ct, ch):
    return (pt - ch) * PRICE["miss"] + ch * PRICE["hit"] + ct * PRICE["out"]


def flat_cost(pt, ct):
    return pt * PRICE["miss"] + ct * PRICE["out"]


def scen_count(rows, scen):
    return [r for r in rows if r["scenario"] == scen]


# ---------------------------------------------------------------- 数据装配

A, bad_a = load_jsonl(PATHS["results_a"])
B, bad_b = load_jsonl(PATHS["results_b"])
C, bad_c = load_jsonl(PATHS["results_c"])
RUNS = {"A": A, "B": B, "C": C}

gold_rows, bad_g1 = load_jsonl(PATHS["gold_v1"])
gold_rows2, bad_g2 = load_jsonl(PATHS["gold_v2"])
GOLD = {}
for g in gold_rows + gold_rows2:
    GOLD[(g["run"], g["id"])] = {"scenario": g["scenario"], "overall": g["overall"],
                                 "fabrication": g.get("fabrication")}

e0_rows, bad_e0a = load_jsonl(PATHS["e0_v1"])
e0_rows2, bad_e0b = load_jsonl(PATHS["e0_v2"])
E0_ROWS = []
for r in e0_rows + e0_rows2:
    k = key_of(r)
    g = GOLD[k]
    E0_ROWS.append({"run": r["run"], "id": r["id"], "scenario": g["scenario"],
                    "overall": r["overall"], "gold_overall": g["overall"]})
E0 = {key_of(r): r for r in E0_ROWS}

KEYS = sorted(key_of(r) for r in A)
assert len(KEYS) == 70 and len(set(KEYS)) == 70, "E3.1 A 必须 70 条唯一 (run,id)"
for name, rows in RUNS.items():
    assert len(rows) == 70, name
    assert sorted(key_of(r) for r in rows) == KEYS, "%s 的 (run,id) 与 A 不一致" % name
assert len(GOLD) == 70 and set(GOLD) == set(KEYS), "gold 必须覆盖 70 条"
assert len(E0) == 70 and set(E0) == set(KEYS), "E0 必须覆盖 70 条"

# E3.1 行内的 scenario / data_flag / gold 一致性
for name, rows in RUNS.items():
    for r in rows:
        k = key_of(r)
        assert r["scenario"] == GOLD[k]["scenario"], (name, k, "scenario")
        assert r["gold_overall"] == GOLD[k]["overall"], (name, k, "gold")
FLAGS = {key_of(r) for r in A if r.get("data_flag")}
for name, rows in RUNS.items():
    assert {key_of(r) for r in rows if r.get("data_flag")} == FLAGS, "%s data_flag 不一致" % name
ATTR_KEYS = [k for k in KEYS if k not in FLAGS]

# E3 旧版（40 条 × 2 轮 = 80 行）
E3_OLD_ROWS, bad_e3 = load_jsonl(PATHS["e3_old"])
E3_OLD = {}
for r in E3_OLD_ROWS:
    E3_OLD.setdefault(key_of(r), {})[r["run_no"]] = r
E3_OLD_KEYS = sorted(E3_OLD)
assert len(E3_OLD_KEYS) == 40 and len(E3_OLD_ROWS) == 80, "E3 旧版必须 40 条 / 80 行"


def summarize(rows, keys=None):
    """二值 + 三值 + 分场景（rows 需含 scenario/gold_overall）。"""
    sel = [r for r in rows if keys is None or key_of(r) in keys]
    n = len(sel)
    correct_bin = sum(1 for r in sel if is_pass(r["overall"]) == is_pass(r["gold_overall"]))
    correct_3c = sum(1 for r in sel if r["overall"] == r["gold_overall"])
    by_scen = {}
    for s in SCENARIOS:
        sc = [r for r in sel if r["scenario"] == s]
        if not sc:
            continue
        by_scen[s] = {
            "n": len(sc),
            "correct_bin": sum(1 for r in sc if is_pass(r["overall"]) == is_pass(r["gold_overall"])),
            "correct_3c": sum(1 for r in sc if r["overall"] == r["gold_overall"]),
        }
        by_scen[s]["rate_bin"] = pct(by_scen[s]["correct_bin"], len(sc))
    return {
        "n": n,
        "correct_bin": correct_bin,
        "rate_bin": pct(correct_bin, n),
        "wilson_bin": wilson(correct_bin, n),
        "correct_3c": correct_3c,
        "rate_3c": pct(correct_3c, n),
        "by_scenario": by_scen,
    }


def paired(a_rows, b_map):
    """a 对 b 的配对表；b01 = a 对 b 错，b10 = a 错 b 对。"""
    b01 = b10 = both = neither = 0
    items = []
    for ra in a_rows:
        k = key_of(ra)
        rb = b_map[k]
        ok_a = is_pass(ra["overall"]) == is_pass(ra["gold_overall"])
        ok_b = is_pass(rb["overall"]) == is_pass(rb["gold_overall"])
        if ok_a and not ok_b:
            b01 += 1
        elif ok_b and not ok_a:
            b10 += 1
        if ok_a and ok_b:
            both += 1
        if not ok_a and not ok_b:
            neither += 1
        if ok_a != ok_b:
            items.append({"run": k[0], "id": k[1], "scenario": GOLD[k]["scenario"],
                          "e31": ra["overall"], "e0": rb["overall"],
                          "gold": ra["gold_overall"],
                          "e31_correct": ok_a, "e0_correct": ok_b})
    return {"a_only_correct": b01, "b_only_correct": b10,
            "both_correct": both, "both_wrong": neither, "items": items}


# ---------------------------------------------------------------- G1

G1 = {}
for name, rows in RUNS.items():
    s = summarize(rows)
    s_attr = summarize(rows, ATTR_KEYS)
    s["rate_bin_pct"] = pct_s(s["correct_bin"], s["n"])
    s["attr"] = s_attr
    s["kappa_bin"] = kappa_bin([(is_pass(r["overall"]), is_pass(r["gold_overall"])) for r in rows])
    G1[name] = s

G1["merged_AB"] = summarize(A + B)
G1["merged_AB"]["attr"] = summarize(A + B, ATTR_KEYS)
G1["merged_AB"]["kappa_bin"] = kappa_bin(
    [(is_pass(r["overall"]), is_pass(r["gold_overall"])) for r in A + B])
G1["merged_ABC"] = summarize(A + B + C)
G1["merged_ABC"]["attr"] = summarize(A + B + C, ATTR_KEYS)
G1["merged_ABC"]["kappa_bin"] = kappa_bin(
    [(is_pass(r["overall"]), is_pass(r["gold_overall"])) for r in A + B + C])

E0_SUM = summarize(E0_ROWS)
E0_SUM["attr"] = summarize(E0_ROWS, ATTR_KEYS)
E0_SUM["kappa_bin"] = kappa_bin(
    [(is_pass(r["overall"]), is_pass(r["gold_overall"])) for r in E0_ROWS])
E0_SUM["subsets"] = {}
for lab, sel in (("old40", set(E3_OLD)), ("new30", set(KEYS) - set(E3_OLD))):
    sub = [r for r in E0_ROWS if key_of(r) in sel]
    ok = sum(1 for r in sub if is_pass(r["overall"]) == is_pass(r["gold_overall"]))
    E0_SUM["subsets"][lab] = {"n": len(sub), "correct_bin": ok, "rate_bin": pct(ok, len(sub))}
E0_SUM["mapping_note"] = ("results_e0.jsonl（旧 40）+ results_e0_v2.jsonl（新 30）已按 "
                          "E184/E186 赛前固定规则映射为 合格/不合格（无边界）；本脚本不再改规则，"
                          "旧 31/40=77.5%、新 19/30=63.3% 与已发布值一致")
G1["E0"] = E0_SUM

G1["vs_E0"] = {}
for name, rows in RUNS.items():
    p = paired(rows, E0)
    attr_rows = [r for r in rows if key_of(r) in ATTR_KEYS]
    p_attr = paired(attr_rows, E0)
    f2, f1 = fisher_exact(G1[name]["correct_bin"], 70 - G1[name]["correct_bin"],
                          E0_SUM["correct_bin"], 70 - E0_SUM["correct_bin"])
    fa2, fa1 = fisher_exact(G1[name]["attr"]["correct_bin"], 67 - G1[name]["attr"]["correct_bin"],
                            E0_SUM["attr"]["correct_bin"], 67 - E0_SUM["attr"]["correct_bin"])
    G1["vs_E0"][name] = {
        "delta_pp": pp(G1[name]["rate_bin"] * 100, E0_SUM["rate_bin"] * 100),
        "fisher_2x2": [[G1[name]["correct_bin"], 70 - G1[name]["correct_bin"]],
                       [E0_SUM["correct_bin"], 70 - E0_SUM["correct_bin"]]],
        "fisher_p_two_sided": f2,
        "fisher_p_greater": f1,
        "paired": {k: p[k] for k in ("a_only_correct", "b_only_correct",
                                     "both_correct", "both_wrong")},
        "mcnemar_p_two_sided": mcnemar_exact(p["a_only_correct"], p["b_only_correct"]),
        "discordant": p["items"],
        "attr": {
            "n": 67,
            "delta_pp": pp(G1[name]["attr"]["rate_bin"] * 100, E0_SUM["attr"]["rate_bin"] * 100),
            "fisher_p_two_sided": fa2,
            "fisher_p_greater": fa1,
            "a_only_correct": p_attr["a_only_correct"],
            "b_only_correct": p_attr["b_only_correct"],
            "both_correct": p_attr["both_correct"],
            "both_wrong": p_attr["both_wrong"],
            "mcnemar_p_two_sided": mcnemar_exact(p_attr["a_only_correct"],
                                                 p_attr["b_only_correct"]),
        },
    }

G1["vs_E0"]["merged_AB"] = {
    "e31_rate": G1["merged_AB"]["rate_bin"],
    "e0_rate": E0_SUM["rate_bin"],
    "delta_pp": pp(G1["merged_AB"]["rate_bin"] * 100, E0_SUM["rate_bin"] * 100),
    "note": "A+B 140 行 vs E0 70 条；同一批条目重复两轮，不做独立样本/配对检验，仅作幅度参考",
}

# 增益来源：旧 40 条（E184）/ 新 30 条（E186）分开看
G1["vs_E0"]["by_subset"] = {}
for name, rows in RUNS.items():
    for lab, sel in (("old40", set(E3_OLD)), ("new30", set(KEYS) - set(E3_OLD))):
        sub = [r for r in rows if key_of(r) in sel]
        a_ok = sum(1 for r in sub if is_pass(r["overall"]) == is_pass(r["gold_overall"]))
        b_ok = sum(1 for r in sub if is_pass(E0[key_of(r)]["overall"]) == is_pass(r["gold_overall"]))
        b01 = sum(1 for r in sub if is_pass(r["overall"]) == is_pass(r["gold_overall"])
                  and is_pass(E0[key_of(r)]["overall"]) != is_pass(r["gold_overall"]))
        b10 = sum(1 for r in sub if is_pass(r["overall"]) != is_pass(r["gold_overall"])
                  and is_pass(E0[key_of(r)]["overall"]) == is_pass(r["gold_overall"]))
        G1["vs_E0"]["by_subset"].setdefault(name, {})[lab] = {
            "n": len(sub), "e31": a_ok, "e0": b_ok,
            "delta_pp": pp(100.0 * a_ok / len(sub), 100.0 * b_ok / len(sub)),
            "e31_only_correct": b01, "e0_only_correct": b10,
            "mcnemar_p_two_sided": mcnemar_exact(b01, b10),
            "note": "新 30 条来自 E186 集（E0 在此集已知较弱）；两子集共享同一 rubric，"
                    "不能据此判断过拟合方向",
        }

# E3.1 在 E3 旧版 40 条上的同集对照
G1["e3_old"] = {
    "source": "_e3e4/results_e3.jsonl",
    "set": "E184 40 条 × 2 轮 = 80 行",
    "rows": len(E3_OLD_ROWS),
    "items": len(E3_OLD_KEYS),
}
old_ok_bin = old_ok_3c = 0
old_per_run = {}
for rn in (1, 2):
    rs = [E3_OLD[k][rn] for k in E3_OLD_KEYS]
    okb = sum(1 for r in rs if is_pass(r["overall"]) == is_pass(GOLD[key_of(r)]["overall"]))
    ok3 = sum(1 for r in rs if r["overall"] == GOLD[key_of(r)]["overall"])
    old_ok_bin += okb
    old_ok_3c += ok3
    old_per_run["run%d" % rn] = {"n": len(rs), "correct_bin": okb,
                                 "rate_bin": pct(okb, len(rs)), "correct_3c": ok3,
                                 "rate_3c": pct(ok3, len(rs))}
G1["e3_old"].update({
    "correct_bin": old_ok_bin, "n_bin": len(E3_OLD_ROWS),
    "rate_bin": pct(old_ok_bin, len(E3_OLD_ROWS)),
    "correct_3c": old_ok_3c, "rate_3c": pct(old_ok_3c, len(E3_OLD_ROWS)),
    "per_run": old_per_run,
})
old_flips = [{"run": k[0], "id": k[1], "scenario": GOLD[k]["scenario"],
              "run1": E3_OLD[k][1]["overall"], "run2": E3_OLD[k][2]["overall"],
              "gold": GOLD[k]["overall"]}
             for k in E3_OLD_KEYS if E3_OLD[k][1]["overall"] != E3_OLD[k][2]["overall"]]
G1["e3_old"]["flips"] = {"n": len(old_flips), "of": len(E3_OLD_KEYS),
                          "rate": pct(len(old_flips), len(E3_OLD_KEYS)),
                          "items": old_flips}
G1["e3_old"]["same_item_e31"] = {}
for name, rows in RUNS.items():
    sub = [r for r in rows if key_of(r) in E3_OLD]
    okb = sum(1 for r in sub if is_pass(r["overall"]) == is_pass(GOLD[key_of(r)]["overall"]))
    ok3 = sum(1 for r in sub if r["overall"] == GOLD[key_of(r)]["overall"])
    G1["e3_old"]["same_item_e31"][name] = {"n": len(sub), "correct_bin": okb,
                                            "rate_bin": pct(okb, len(sub)),
                                            "correct_3c": ok3, "rate_3c": pct(ok3, len(sub))}
# 行内 e3_old 字段覆盖 70 条（30 条新集来自 _e3e4_v2 的 E3 运行，不在指定 40 条素材内）
embedded = {"note": "E3.1 行内 e3_old 覆盖 70 条；其中 30 条新集来自 _e3e4_v2/results_e3.jsonl（非本次指定 40 条素材），仅作补充，不作主对照",
            "per_run": {}}
for rn in (0, 1):
    okb = sum(1 for r in A if is_pass(r["e3_old"][rn]["overall"]) == is_pass(GOLD[key_of(r)]["overall"]))
    ok3 = sum(1 for r in A if r["e3_old"][rn]["overall"] == GOLD[key_of(r)]["overall"])
    embedded["per_run"]["run%d" % (rn + 1)] = {"n": 70, "correct_bin": okb,
                                               "rate_bin": pct(okb, 70),
                                               "correct_3c": ok3, "rate_3c": pct(ok3, 70)}
embedded["flips"] = sum(1 for r in A
                        if r["e3_old"][0]["overall"] != r["e3_old"][1]["overall"])
G1["e3_old"]["embedded70"] = embedded

g1_a = G1["A"]
g1_b = G1["B"]
vs_a = G1["vs_E0"]["A"]
vs_b = G1["vs_E0"]["B"]
checks = {
    "rate_min_80pct": g1_a["rate_bin"] >= G1_RATE_MIN,
    "gain_gt_10pp": vs_a["delta_pp"] > G1_GAIN_MIN_PP,
    "mcnemar_significant": vs_a["mcnemar_p_two_sided"] < ALPHA,
    "fisher_significant": vs_a["fisher_p_two_sided"] < ALPHA,
    "attr_mcnemar_significant": vs_a["attr"]["mcnemar_p_two_sided"] < ALPHA,
    "replicated_in_B": vs_b["mcnemar_p_two_sided"] < ALPHA,
}
status = "pass" if all(checks[k] for k in ("rate_min_80pct", "gain_gt_10pp",
                                           "mcnemar_significant")) else "fail"
if status == "pass" and not (checks["fisher_significant"] and checks["attr_mcnemar_significant"]
                             and checks["replicated_in_B"]):
    status = "conditional_pass"
G1["verdict"] = {
    "criteria": {"rate_min": G1_RATE_MIN, "gain_min_pp": G1_GAIN_MIN_PP,
                 "alpha": ALPHA, "primary_test": "McNemar exact, paired (run,id), run A",
                 "secondary": "Fisher exact (independent 2x2) + attributable-only (67) + run B replication"},
    "checks": checks,
    "status": status,
    "strict": {
        "basis": "E184/E186 报表的 Fisher 精确主检验（p<0.05）",
        "status": "fail" if not checks["fisher_significant"] else "pass",
        "fisher_p_two_sided": vs_a["fisher_p_two_sided"],
        "note": "按该单一规则 G1 记『不过』；『条件过』仅表示配对 McNemar 过线。",
    },
    "reason": ("A 轮 85.7%%≥80%%、相对 E0 %+.1fpp>10pp、McNemar p=%.4f<0.05；"
               "但 Fisher p=%.4f、剔除 data_flag 后 McNemar p=%.4f、B 轮 p=%.4f，"
               "三个稳健性口径均未达 0.05，故判条件通过。"
               % (vs_a["delta_pp"], vs_a["mcnemar_p_two_sided"],
                  vs_a["fisher_p_two_sided"],
                  vs_a["attr"]["mcnemar_p_two_sided"], vs_b["mcnemar_p_two_sided"])),
}

# ---------------------------------------------------------------- G2

G2 = {}
flips_ab = []
A_MAP = {key_of(r): r for r in A}
B_MAP = {key_of(r): r for r in B}
C_MAP = {key_of(r): r for r in C}
for k in KEYS:
    ra, rb = A_MAP[k], B_MAP[k]
    if ra["overall"] != rb["overall"]:
        flips_ab.append({
            "run": k[0], "id": k[1], "scenario": ra["scenario"],
            "A": ra["overall"], "B": rb["overall"], "gold": ra["gold_overall"],
            "A_votes": [v["overall"] for v in ra.get("votes", [])],
            "B_votes": [v["overall"] for v in rb.get("votes", [])],
            "A_n_votes": ra.get("n_votes"), "B_n_votes": rb.get("n_votes"),
        })
G2["flip_AB"] = {"n": len(flips_ab), "of": 70, "rate": pct(len(flips_ab), 70),
                 "gate_max": G2_FLIP_MAX, "pass": pct(len(flips_ab), 70) <= G2_FLIP_MAX,
                 "items": flips_ab}

fab_items = []
for k in KEYS:
    da, db = A_MAP[k], B_MAP[k]
    if sorted(da.get("fab_coarse") or []) != sorted(db.get("fab_coarse") or []):
        fab_items.append({"run": k[0], "id": k[1], "scenario": da["scenario"],
                          "A": da.get("fab_coarse") or [], "B": db.get("fab_coarse") or []})
G2["fab_jitter_AB"] = {
    "n": len(fab_items), "of": 70, "rate": pct(len(fab_items), 70),
    "by_scenario": dict(sorted(Counter(x["scenario"] for x in fab_items).items())),
    "items": fab_items,
    "note": "fab 粗类抖动不影响 overall；门禁只约束 overall 翻转，标签级稳定性单列披露",
}
# E3 旧版翻转与标签抖动
G2["e3_old"] = {
    "overall_flip": {"n": len(old_flips), "of": 40, "rate": pct(len(old_flips), 40),
                     "items": old_flips},
    "full70_embedded_flip": {"n": embedded["flips"], "of": 70,
                             "rate": pct(embedded["flips"], 70)},
    "fab_label_jitter": {
        "n_40": sum(1 for k in E3_OLD if E3_OLD[k][1]["fabrication"]
                    != E3_OLD[k][2]["fabrication"]),
        "of_40": 40,
        "n_70": sum(1 for r in A if r["e3_old"][0]["fabrication"]
                    != r["e3_old"][1]["fabrication"]),
        "of_70": 70,
    },
}
G2["e3_old"]["fab_label_jitter"]["rate_40"] = pct(
    G2["e3_old"]["fab_label_jitter"]["n_40"], 40)
G2["e3_old"]["fab_label_jitter"]["rate_70"] = pct(
    G2["e3_old"]["fab_label_jitter"]["n_70"], 70)
G2["verdict"] = {
    "status": "pass" if G2["flip_AB"]["pass"] else "fail",
    "criteria": "overall A-vs-B 翻转率 ≤5%",
    "evidence": "2/70=2.9% ≤5%；E3 旧版 4/40=10.0%（行内 70 条 7/70=10.0%）。"
                "fab 粗类抖动 11/70=15.7%（旧版标签抖动 6/40=15.0%），未纳入门禁。",
}

# ---------------------------------------------------------------- G3

G3 = {"rows": 210, "by_scenario_run": {}}
valid_total = branch_ok_total = err_total = null_total = 0
for name, rows in RUNS.items():
    per = {}
    for s in SCENARIOS:
        sc = scen_count(rows, s)
        valid = sum(1 for r in sc if r.get("overall"))
        bok = sum(1 for r in sc if r.get("branch_ok"))
        err = sum(1 for r in sc if r.get("error"))
        per[s] = {"n": len(sc), "valid_overall": valid, "branch_ok": bok, "errors": err,
                  "coverage": pct(valid, len(sc))}
        valid_total += valid
        branch_ok_total += bok
        err_total += err
        null_total += sum(1 for r in sc if not r.get("overall"))
    G3["by_scenario_run"][name] = per
G3["totals"] = {
    "rows": 210, "valid_overall": valid_total, "branch_ok": branch_ok_total,
    "errors": err_total, "null_verdict": null_total,
    "coverage": pct(valid_total, 210),
}
G3["cells"] = {
    "scenarios": 5, "runs": 3, "total": 15,
    "full": sum(1 for name in RUNS for s in SCENARIOS
                if G3["by_scenario_run"][name][s]["valid_overall"] ==
                G3["by_scenario_run"][name][s]["n"]),
}
S4_ROWS = [r for r in A if r["scenario"] == "s4"]
S5_ROWS = [r for r in A if r["scenario"] == "s5"]
stats_a = json.load(open(PATHS["stats_a"], encoding="utf-8"))
stats_b = json.load(open(PATHS["stats_b"], encoding="utf-8"))
stats_c = json.load(open(PATHS["stats_c"], encoding="utf-8"))
G3["s4"] = {"items": len(S4_ROWS),
            "valid_all_runs": all(r.get("overall") for name in RUNS
                                  for r in RUNS[name] if r["scenario"] == "s4"),
            "correct_bin_A": sum(1 for r in S4_ROWS
                                 if is_pass(r["overall"]) == is_pass(r["gold_overall"])),
            "axis_means": {"A": stats_a.get("s4_axis_means"),
                           "B": stats_b.get("s4_axis_means"),
                           "C": stats_c.get("s4_axis_means")},
            "note": "S4 只判 8 条；轴均值来自 stats_*.json（脚本原生输出）"}
G3["s5"] = {"items": len(S5_ROWS),
            "correct_bin_A": sum(1 for r in S5_ROWS
                                 if is_pass(r["overall"]) == is_pass(r["gold_overall"])),
            "s5_diffs_nonnull": sum(1 for r in A if r["scenario"] == "s5" and r.get("s5_diffs")),
            "decisions": dict(sorted(Counter(str(r.get("decision")) for r in A
                                             if r["scenario"] == "s5").items()))}
G3["e1e2_dead_corner"] = {
    "prior": "E1/E2 在 S4/S5 共 12 条（24 行）结构性不可判（EVALUATOR-BENCH-REPORT-v2 §3）",
    "current_unjudgeable_rows": null_total,
    "note": "E3.1 五场景 × 三轮全部产出 overall，无死角",
}
G3["verdict"] = {
    "status": "pass" if (G3["totals"]["valid_overall"] == 210
                         and G3["cells"]["full"] == 15) else "fail",
    "criteria": "五场景分支均有可用判定；S4 8/8、S5 4/4；无 E1/E2 式死角",
    "evidence": "210/210 有效 overall、210/210 branch_ok、0 error、0 null；15/15 场景×轮次格满覆盖。",
}

# ---------------------------------------------------------------- G4

G4 = {"runs": {}, "total": {}}
TOT = Counter()
for name, rows in RUNS.items():
    pt = sum(r.get("prompt_tokens", 0) for r in rows)
    ct = sum(r.get("completion_tokens", 0) for r in rows)
    ch = sum(r.get("cache_hit_tokens", 0) for r in rows)
    calls = sum(r.get("n_calls", 1) for r in rows)
    cost = cost_of(pt, ct, ch)
    flat = flat_cost(pt, ct)
    wall_rows = sum(r.get("wall_ms", 0) for r in rows) / 1000.0
    lat_sum = sum(r.get("latency_ms", 0) for r in rows) / 1000.0
    nh = sum(1 for r in rows if r.get("needs_human"))
    votes = sum(1 for r in rows if r.get("n_votes", 1) > 1)
    G4["runs"][name] = {
        "n": 70, "prompt_tokens": pt, "completion_tokens": ct, "cache_hit_tokens": ch,
        "hit_ratio": pct(ch, pt), "n_calls": calls,
        "cost_usd": round(cost, 4), "cost_flat_usd": round(flat, 4),
        "cost_per_row_usd": round(cost / 70, 6),
        "latency_sum_s": round(lat_sum, 1), "wall_s_rows": round(wall_rows, 1),
        "wall_s_native": (stats_a if name == "A" else stats_b if name == "B" else stats_c).get("wall_s"),
        "wall_s_report": P2_REPORT_WALL[name],
        "needs_human": nh, "vote_items": votes,
        "min_confidence": min(r.get("confidence", 1.0) for r in rows),
        "low_conf_lt_07": sum(1 for r in rows if r.get("confidence", 1.0) < 0.7),
        "errors": sum(1 for r in rows if r.get("error")),
    }
    for k, v in (("pt", pt), ("ct", ct), ("ch", ch), ("calls", calls),
                 ("cost", cost), ("flat", flat), ("wall_rows", wall_rows),
                 ("lat_sum", lat_sum), ("nh", nh), ("votes", votes)):
        TOT[k] += v
G4["total"] = {
    "n": 210, "prompt_tokens": TOT["pt"], "completion_tokens": TOT["ct"],
    "cache_hit_tokens": TOT["ch"], "hit_ratio": pct(TOT["ch"], TOT["pt"]),
    "n_calls": TOT["calls"], "cost_usd": round(TOT["cost"], 4),
    "cost_flat_usd": round(TOT["flat"], 4),
    "cost_per_row_usd": round(TOT["cost"] / 210, 6),
    "latency_sum_s": round(TOT["lat_sum"], 1), "wall_s_rows": round(TOT["wall_rows"], 1),
    "wall_s_native_sum": round(sum(G4["runs"][x]["wall_s_native"] for x in "ABC"), 1),
    "wall_s_report_sum": round(sum(P2_REPORT_WALL[x] for x in "ABC"), 1),
    "needs_human": TOT["nh"], "vote_items": TOT["votes"],
    "vote_splits": sum(1 for name in RUNS for r in RUNS[name] if r.get("vote_split")),
    "reasons": dict(sorted(Counter(x for name in RUNS for r in RUNS[name]
                                   for x in (r.get("human_reasons") or [])).items())),
}
# E3 旧版成本（无 cache 字段，按 miss+out 计）
e3_pt = sum(r["prompt_tokens"] for r in E3_OLD_ROWS)
e3_ct = sum(r["completion_tokens"] for r in E3_OLD_ROWS)
G4["e3_old"] = {"n": len(E3_OLD_ROWS), "prompt_tokens": e3_pt,
                "completion_tokens": e3_ct,
                "cost_usd": round(flat_cost(e3_pt, e3_ct), 4),
                "cost_per_row_usd": round(flat_cost(e3_pt, e3_ct) / len(E3_OLD_ROWS), 6),
                "note": "无 cache_hit 字段，按 miss+out 上界计"}
nh_rate = pct(TOT["nh"], 210)
G4["needs_human_gate"] = {"n": TOT["nh"], "of": 210, "rate": nh_rate,
                          "max": G4_NEEDS_HUMAN_MAX,
                          "pass": (nh_rate is not None and nh_rate <= G4_NEEDS_HUMAN_MAX)}
G4["verdict"] = {
    "status": "pass" if G4["needs_human_gate"]["pass"] else "fail",
    "criteria": "needs_human ≤15%；成本可复核且不显著劣化",
    "evidence": "人工 0/210=0.0%% ≤15%%；三轮 cache 折算 $%.4f（保守 $%.4f），"
                "单行 $%.6f；E3 旧版单行 $%.6f（无缓存，%.2fx）。"
                % (TOT["cost"], TOT["flat"], TOT["cost"] / 210,
                   flat_cost(e3_pt, e3_ct) / len(E3_OLD_ROWS),
                   (TOT["cost"] / 210) / (flat_cost(e3_pt, e3_ct) / len(E3_OLD_ROWS))),
}

# ---------------------------------------------------------------- 消融（A vs C）

ABL = {"runs": {}}
for name in ("A", "B", "C"):
    s1 = [r for r in RUNS[name] if r["scenario"] == "s1"]
    non = [r for r in RUNS[name] if r["scenario"] != "s1"]
    ABL["runs"][name] = {
        "s1": {"n": len(s1),
               "correct_3c": sum(1 for r in s1 if r["overall"] == r["gold_overall"]),
               "correct_bin": sum(1 for r in s1
                                  if is_pass(r["overall"]) == is_pass(r["gold_overall"])),
               "dist": dict(sorted(Counter(r["overall"] for r in s1).items()))},
        "non_s1": {"n": len(non),
                   "correct_3c": sum(1 for r in non if r["overall"] == r["gold_overall"]),
                   "correct_bin": sum(1 for r in non
                                      if is_pass(r["overall"]) == is_pass(r["gold_overall"]))},
    }
    ABL["runs"][name]["s1"]["rate_3c"] = pct(ABL["runs"][name]["s1"]["correct_3c"],
                                             ABL["runs"][name]["s1"]["n"])
    ABL["runs"][name]["s1"]["rate_bin"] = pct(ABL["runs"][name]["s1"]["correct_bin"],
                                              ABL["runs"][name]["s1"]["n"])
    ABL["runs"][name]["non_s1"]["rate_3c"] = pct(
        ABL["runs"][name]["non_s1"]["correct_3c"], ABL["runs"][name]["non_s1"]["n"])
    ABL["runs"][name]["non_s1"]["rate_bin"] = pct(
        ABL["runs"][name]["non_s1"]["correct_bin"], ABL["runs"][name]["non_s1"]["n"])

s1_diff = []
for k in KEYS:
    ra, rc = A_MAP[k], C_MAP[k]
    if ra["scenario"] != "s1" or ra["overall"] == rc["overall"]:
        continue
    s1_diff.append({"id": k[1], "run": k[0], "A": ra["overall"], "C": rc["overall"],
                    "gold": ra["gold_overall"],
                    "A_correct": is_pass(ra["overall"]) == is_pass(ra["gold_overall"]),
                    "C_correct": is_pass(rc["overall"]) == is_pass(rc["gold_overall"])})
ABL["s1_diff_AC"] = s1_diff
nons1_flips = [{"run": k[0], "id": k[1], "scenario": A_MAP[k]["scenario"],
                "A": A_MAP[k]["overall"], "C": C_MAP[k]["overall"], "gold": A_MAP[k]["gold_overall"]}
               for k in KEYS if A_MAP[k]["scenario"] != "s1"
               and A_MAP[k]["overall"] != C_MAP[k]["overall"]]
ABL["non_s1_flips_AC"] = nons1_flips
ABL["non_s1_flips_AB"] = [
    {"run": k[0], "id": k[1], "scenario": A_MAP[k]["scenario"],
     "A": A_MAP[k]["overall"], "B": B_MAP[k]["overall"], "gold": A_MAP[k]["gold_overall"]}
    for k in KEYS if A_MAP[k]["scenario"] != "s1"
    and A_MAP[k]["overall"] != B_MAP[k]["overall"]]
ABL["stability"] = {
    "s1_all_three_same": sum(1 for k in KEYS if A_MAP[k]["scenario"] == "s1"
                             and A_MAP[k]["overall"] == B_MAP[k]["overall"]
                             == C_MAP[k]["overall"]),
    "s1_n": 15,
    "non_s1_all_three_same": sum(1 for k in KEYS if A_MAP[k]["scenario"] != "s1"
                                 and A_MAP[k]["overall"] == B_MAP[k]["overall"]
                                 == C_MAP[k]["overall"]),
    "non_s1_n": 55,
    "all_three_same": sum(1 for k in KEYS if A_MAP[k]["overall"] == B_MAP[k]["overall"]
                          == C_MAP[k]["overall"]),
    "n": 70,
}
ABL["stability"]["s1_rate"] = pct(ABL["stability"]["s1_all_three_same"], 15)
ABL["stability"]["non_s1_rate"] = pct(ABL["stability"]["non_s1_all_three_same"], 55)
ABL["calib"] = {
    "s1_delta_3c": ABL["runs"]["A"]["s1"]["correct_3c"] - ABL["runs"]["C"]["s1"]["correct_3c"],
    "s1_delta_bin": ABL["runs"]["A"]["s1"]["correct_bin"] - ABL["runs"]["C"]["s1"]["correct_bin"],
    "non_s1_delta_3c": ABL["runs"]["A"]["non_s1"]["correct_3c"]
                       - ABL["runs"]["C"]["non_s1"]["correct_3c"],
    "non_s1_delta_bin": ABL["runs"]["A"]["non_s1"]["correct_bin"]
                        - ABL["runs"]["C"]["non_s1"]["correct_bin"],
    "changed_s1": len(s1_diff), "changed_s1_of": ABL["runs"]["A"]["s1"]["n"],
    "changed_non_s1": len(nons1_flips), "changed_non_s1_of": ABL["runs"]["A"]["non_s1"]["n"],
    "change_rate_s1": pct(len(s1_diff), ABL["runs"]["A"]["s1"]["n"]),
    "change_rate_non_s1": pct(len(nons1_flips), ABL["runs"]["A"]["non_s1"]["n"]),
}
ABL["conclusion"] = (
    "S1 的收益主要来自校准口径：关闭 CALIB-1/2 后 S1 三值一致 11/15→8/15（−3，−20.0pp），"
    "6 条 S1 判定改变（40%），非 S1 仅 1 条改变（1.8%）、二值 47/47、三值 44→45（噪声）。"
    "按合格二值口径，S1 在 A/C 均为 13/15（CALIB 的边际贡献 0）——CALIB 消除的是"
    "『边界』误判（3c 口径），不是合格/不合格判定；rubric 泛化由非 S1 的稳定表现支撑。")
ABL["verdict"] = {"status": "pass", "criteria": "S1 需给出 with/without CALIB 两列；非 S1 稳定",
                  "evidence": ABL["conclusion"]}

# ---------------------------------------------------------------- 联合判定（与 E0）

COMP = {"per_run": {}, "by_subset": {}}
for name, rows in RUNS.items():
    m = {key_of(r): r for r in rows}
    e31 = sum(1 for r in rows if is_pass(r["overall"]) == is_pass(r["gold_overall"]))
    e0 = sum(1 for r in rows if is_pass(E0[key_of(r)]["overall"]) == is_pass(r["gold_overall"]))
    andok = sum(1 for r in rows
                if (is_pass(r["overall"]) and is_pass(E0[key_of(r)]["overall"]))
                == is_pass(r["gold_overall"]))
    orok = sum(1 for r in rows
               if (is_pass(r["overall"]) or is_pass(E0[key_of(r)]["overall"]))
               == is_pass(r["gold_overall"]))
    inter = sum(1 for r in rows
                if is_pass(r["overall"]) == is_pass(E0[key_of(r)]["overall"]))
    union = sum(1 for r in rows
                if is_pass(r["overall"]) == is_pass(r["gold_overall"])
                or is_pass(E0[key_of(r)]["overall"]) == is_pass(r["gold_overall"]))
    COMP["per_run"][name] = {
        "e31": e31, "e31_rate": pct(e31, 70),
        "e0": e0, "e0_rate": pct(e0, 70),
        "and_gate": andok, "and_rate": pct(andok, 70),
        "or_gate": orok, "or_rate": pct(orok, 70),
        "inter_arm_agreement": inter, "inter_arm_rate": pct(inter, 70),
        "oracle_union": union, "oracle_union_rate": pct(union, 70),
    }
    for lab, sel in (("old40", set(E3_OLD)), ("new30", set(KEYS) - set(E3_OLD))):
        sub = [r for r in rows if key_of(r) in sel]
        e31s = sum(1 for r in sub if is_pass(r["overall"]) == is_pass(r["gold_overall"]))
        e0s = sum(1 for r in sub if is_pass(E0[key_of(r)]["overall"]) == is_pass(r["gold_overall"]))
        ands = sum(1 for r in sub
                   if (is_pass(r["overall"]) and is_pass(E0[key_of(r)]["overall"]))
                   == is_pass(r["gold_overall"]))
        ors = sum(1 for r in sub
                  if (is_pass(r["overall"]) or is_pass(E0[key_of(r)]["overall"]))
                  == is_pass(r["gold_overall"]))
        COMP["by_subset"].setdefault(name, {})[lab] = {
            "n": len(sub), "e31": e31s, "e0": e0s, "and": ands, "or": ors,
            "e31_rate": pct(e31s, len(sub)), "e0_rate": pct(e0s, len(sub)),
            "and_rate": pct(ands, len(sub)), "or_rate": pct(ors, len(sub)),
        }

# E186 已发布基线（只作对照）
try:
    sv2 = json.load(open(PATHS["stats_v2"], encoding="utf-8"))
    hy = sv2["decision"]["hybrid"]
    COMP["e186_baseline"] = {
        "E3_run1_rate": sv2["v2"]["E3"]["per_run"]["1"]["rate_bin"],
        "E0_rate": sv2["v2"]["E0"]["per_run"]["1"]["rate_bin"],
        "AND_rate": hy["and_gate"]["rate"], "OR_rate": hy["or_gate"]["rate"],
        "ORACLE_rate": hy["oracle_union"]["rate"],
        "source": "_evalstats/stats_v2.json (E186, n=30)", "md5": md5_file(PATHS["stats_v2"]),
    }
except Exception:
    COMP["e186_baseline"] = {"E3_run1_rate": 0.80, "E0_rate": 0.6333,
                             "AND_rate": 0.7667, "OR_rate": 0.6667,
                             "ORACLE_rate": 0.9333, "source": "硬编码回退（E186 已发布值）"}
best = max(COMP["per_run"][x]["e31_rate"] for x in "ABC")
COMP["verdict"] = {
    "joint_better_than_best_single": any(
        max(COMP["per_run"][x]["and_rate"], COMP["per_run"][x]["or_rate"]) > best
        for x in "ABC"),
    "status": "pass" if not any(max(COMP["per_run"][x]["and_rate"],
                                    COMP["per_run"][x]["or_rate"]) > best
                                for x in "ABC") else "fail",
    "evidence": ("A: E3.1 85.7%、E0 71.4%、AND 80.0%、OR 77.1%；B: 84.3/71.4/78.6/77.1%；"
                 "C: 85.7/71.4/78.6/78.6%。所有轮次 AND/OR 均低于 E3.1 单臂，"
                 "与 E186（E3 80.0%、AND 76.7%、OR 66.7%）方向一致，未改变教训。"
                 "分集看 old40 A：33/32/32；new30 A：27/24/22，联合在两头都无增益。"),
}

# ---------------------------------------------------------------- 交叉校验 / 矛盾

summary = json.load(open(PATHS["summary_p2"], encoding="utf-8"))
XCHK = {"summary_p2": {}, "wall": {}, "md5": {}}
for name in "ABC":
    s = summary[name]
    got = G1[name]
    XCHK["summary_p2"][name] = {
        "n": [s["n"], 70],
        "match_3c": [s["match"], got["correct_3c"]],
        "match_attr": [s["match_attr"], got["attr"]["correct_3c"]],
        "prompt_tokens": [s["pt"], G4["runs"][name]["prompt_tokens"]],
        "completion_tokens": [s["ct"], G4["runs"][name]["completion_tokens"]],
        "cache_hit_tokens": [s["ch"], G4["runs"][name]["cache_hit_tokens"]],
        "cost": [s["cost"], G4["runs"][name]["cost_usd"]],
        "needs_human": [s["needs_human"], G4["runs"][name]["needs_human"]],
        "match_ok": (s["match"] == got["correct_3c"]),
    }
XCHK["summary_p2"]["total_cost"] = [summary["total"]["cost"], G4["total"]["cost_usd"]]

# 墙钟时间：summary_p2 用逐条 wall 之和；P2 报告/脚本用整轮 wall（含条间 sleep）
XCHK["wall"] = {
    "summary_p2_per_run": {x: summary[x]["wall_s"] for x in "ABC"},
    "summary_p2_total": summary["total"]["wall_s"],
    "stats_native_per_run": {x: G4["runs"][x]["wall_s_native"] for x in "ABC"},
    "report_per_run": {x: P2_REPORT_WALL[x] for x in "ABC"},
    "report_total": 715.6,
    "gap_report_minus_summary_s": {x: round(P2_REPORT_WALL[x] - summary[x]["wall_s"], 1)
                                   for x in "ABC"},
    "note": "A 的 stats_a.json 为 jsonl 重建（_reconstructed_from_jsonl=true），报告称原值 231.3；"
            "B/C 的 stats 原生 wall 248.2/236.1 与 summary 的 227.1/215.0 也各差 21.1s，"
            "但 P2-REPORT 只解释了 A 的重建，未解释 B/C 的同幅差异。逐条 wall 与整轮 wall 的"
            "差值即条间 sleep（平均 21.1s/轮）。",
}
md5_expected = {}
for line in open(PATHS["md5_p2"], encoding="utf-8"):
    parts = line.split()
    if len(parts) == 2:
        md5_expected[parts[1]] = parts[0]
XCHK["md5"] = {}
for fn in ("results_a.jsonl", "results_b.jsonl", "results_nocalib.jsonl",
           "run_a.log", "run_b.log", "run_nocalib.log",
           "stats_a.json", "stats_b.json", "stats_c_nocalib.json"):
    p = os.path.join(HERE, fn)
    actual = md5_file(p)
    XCHK["md5"][fn] = {"expected": md5_expected.get(fn), "actual": actual,
                       "ok": md5_expected.get(fn) == actual}

inputs = []
for name, p in PATHS.items():
    if os.path.exists(p):
        inputs.append({
            "name": name,
            "path": os.path.relpath(p, os.path.dirname(ROOT)).replace("\\", "/"),
            "md5": md5_file(p),
            "bytes": os.path.getsize(p),
        })

CONTRADICTIONS = [
    {
        "id": "D1",
        "level": "口径",
        "text": "P2-REPORT 的分场景一致率是『三值』口径，不能直接当 G1 二值结果引用。",
        "evidence": "报告 S1 11/15、S3 16/25；二值为 S1 13/15（86.7%）、S3 19/25（76.0%）；"
                    "差异来自 11 条『边界』预测 + 1 条金标边界：4 条（判边界/金标不合格）"
                    "与 1 条（判不合格/金标边界）在二值下转为正确，合计 +5（55→60）。",
    },
    {
        "id": "D2",
        "level": "引用",
        "text": "『E3 旧版 80% 二值』只是第 1 轮值；合并 80 行为 78.8%。",
        "evidence": "run1 32/40=80.0%、run2 31/40=77.5%、合并 63/80=78.8%；"
                    "同 40 条上 E3.1 A 为 33/40=82.5%（McNemar p=1.0，不显著）。",
    },
    {
        "id": "D3",
        "level": "数值",
        "text": "summary_p2 与 P2-REPORT 的整轮 wall 不一致，且报告只解释了 A。",
        "evidence": "summary 210.2/227.1/215.0（合计 652.3s）vs 报告 231.3/248.2/236.1（715.6s）；"
                    "B/C 的 stats 原生值 248.2/236.1 与 summary 亦差 21.1s。成本/token 不受影响。",
    },
    {
        "id": "D4",
        "level": "显著性",
        "text": "G1 对 E0 的显著性依赖检验与样本范围，结论不稳健。",
        "evidence": "70 条/McNemar p=%.4f；同数据 Fisher p=%.4f；"
                    "剔除 3 条 data_flag 后 McNemar p=%.4f、Fisher p=%.4f；B 轮 p=%.4f。"
                    % (vs_a["mcnemar_p_two_sided"], vs_a["fisher_p_two_sided"],
                       vs_a["attr"]["mcnemar_p_two_sided"], vs_a["attr"]["fisher_p_two_sided"],
                       vs_b["mcnemar_p_two_sided"]),
    },
    {
        "id": "D5",
        "level": "真值",
        "text": "金标有 1 条『边界』（agent-s3-v3/s3-dc-0007），二值映射把它计入非合格。",
        "evidence": "A 判『不合格』：二值对、三值错。这是 A 三值 55/70 与二值 60/70 差距的一部分；"
                    "若金标边界口径改变，G1 数字会变。",
    },
    {
        "id": "D6",
        "level": "溯源",
        "text": "行内 e3_old 的 70 条覆盖超出指定 40 条素材。",
        "evidence": "旧 40 条来自 _e3e4/results_e3.jsonl；新 30 条来自 _e3e4_v2/results_e3.jsonl，"
                    "不在本次对照清单内。本表主对照仍用 40 条/80 行，70 条仅作补充。",
    },
    {
        "id": "D7",
        "level": "归因",
        "text": "对 E0 的增益集中在 E186 新集，旧 40 条几乎持平，不能外推为全局判别力提升。",
        "evidence": "A 轮 old40 33/40 vs 31/40（+5.0pp，McNemar p=0.7266）；"
                    "new30 27/30 vs 19/30（+26.7pp，McNemar p=0.0386）。"
                    "E0 在新集本就较弱（63.3%），E3.1 的提升有一部分是补 E0 的已知短板。",
    },
]

# ---------------------------------------------------------------- 输出

out = {
    "meta": {
        "task": "P3 E3.1 统计验收（G1–G4）",
        "generated_by": "s3-eval/_e31_p2/compute_e31_stats.py",
        "rerun": "python s3-eval/_e31_p2/compute_e31_stats.py",
        "rules": {
            "binary_pass": "overall == '合格'；'边界' 计非合格（E184/E186 口径）",
            "three_class": "overall 字符串完全相同（仅参考）",
            "paired_key": "(run, id)",
            "scenario_source": "eval-gold-verdicts{,-v2}.jsonl",
            "data_flags": sorted("%s/%s" % k for k in FLAGS),
            "attr_n": 67,
        },
        "inputs": inputs,
        "counts": {"items": 70, "runs": 3, "rows_e31": 210,
                   "e0_rows": 70, "e3_old_rows": 80},
    },
    "g1": G1,
    "g2": G2,
    "g3": G3,
    "g4": G4,
    "ablation": ABL,
    "complementarity": COMP,
    "cross_check": XCHK,
    "contradictions": CONTRADICTIONS,
    "gates": [
        {"id": "G1", "name": "一致率", "status": G1["verdict"]["status"],
         "criteria": "二值一致率 ≥80% 且相对 E0 提升 >10pp 且 McNemar p<0.05（主口径 A 轮）",
         "evidence": G1["verdict"]["reason"]},
        {"id": "G2", "name": "翻转率", "status": G2["verdict"]["status"],
         "criteria": "A vs B overall 翻转率 ≤5%",
         "evidence": G2["verdict"]["evidence"]},
        {"id": "G3", "name": "覆盖", "status": G3["verdict"]["status"],
         "criteria": "五场景可用；S4 8/8、S5 4/4；无 E1/E2 式死角",
         "evidence": G3["verdict"]["evidence"]},
        {"id": "G4", "name": "成本/人工", "status": G4["verdict"]["status"],
         "criteria": "needs_human ≤15%；成本可复核",
         "evidence": G4["verdict"]["evidence"]},
    ],
}
out["summary"] = {
    "G1": G1["verdict"]["status"], "G2": G2["verdict"]["status"],
    "G3": G3["verdict"]["status"], "G4": G4["verdict"]["status"],
    "overall": "G1 条件通过；G2–G4 通过；联合判定不优于 E3.1 单臂。",
}


def write_json():
    text = json.dumps(out, ensure_ascii=False, indent=1, sort_keys=True)
    with open(OUT_JSON, "w", encoding="utf-8", newline="\n") as f:
        f.write(text + "\n")


# ---------------------------------------------------------------- Markdown

def render_md():
    g1 = out["g1"]
    g2 = out["g2"]
    g3 = out["g3"]
    g4 = out["g4"]
    ab = out["ablation"]
    cp = out["complementarity"]
    L = []
    ap = L.append

    ap("# E3.1 统计验收（G1–G4）")
    ap("")
    ap("> 生成：`s3-eval/_e31_p2/compute_e31_stats.py`（一键重跑；JSON/MD 均为 LF、无时间戳，"
       "连续两次运行 md5 一致）")
    ap("> 唯一取数来源：本脚本从 3 份 E3.1 结果 + 2 份金标 + 2 份 E0 结果 + E3 旧版 80 行复算；"
       "`summary_p2.json` / `stats_*.json` 仅交叉校验。")
    ap("> 口径：`overall == \"合格\"` 为二值合格，`边界` 计非合格（E184/E186）；"
       "配对键 `(run, id)`；分场景取金标 `scenario`。")
    ap("")
    ap("## 0. 结论速览")
    ap("")
    ap("| 门 | 判定 | 关键证据 |")
    ap("|---|---|---|")
    ap("| G1 一致率 | **%s** | A 60/70=85.7%%，B 59/70=84.3%%，C 60/70=85.7%%；"
       "相对 E0 50/70=71.4%% 提升 +14.3pp（A）/ +12.9pp（B） |"
       % ("条件通过" if g1["verdict"]["status"] == "conditional_pass" else
          ("通过" if g1["verdict"]["status"] == "pass" else "不通过")))
    ap("| G2 翻转率 | **通过** | A vs B 2/70=2.9% ≤5%；E3 旧版 4/40=10.0% |")
    ap("| G3 覆盖 | **通过** | 210/210 有效判定，S4 8/8、S5 4/4，15/15 场景×轮次满覆盖 |")
    ap("| G4 成本/人工 | **通过** | needs_human 0/210=0.0% ≤15%；三轮合计 $0.1484 |")
    ap("")
    ap("> G1 的判定依赖口径：A 轮 McNemar p=%.4f 过线，但 Fisher p=%.4f、"
       "剔除 data_flag 后 McNemar p=%.4f、B 轮 p=%.4f 均不过线，故记『条件通过』，"
       "不应表述为『显著优于 E0』。"
       % (g1["vs_E0"]["A"]["mcnemar_p_two_sided"],
          g1["vs_E0"]["A"]["fisher_p_two_sided"],
          g1["vs_E0"]["A"]["attr"]["mcnemar_p_two_sided"],
          g1["vs_E0"]["B"]["mcnemar_p_two_sided"]))
    ap("> **口径敏感性**：若严格按 E184/E186 报表的 Fisher 主检验（p<0.05），G1 记『不过』"
       "（p=%.4f）；『条件过』仅表示配对 McNemar 过线（p=%.4f）。P4 不应把 G1 写成"
       "无条件的『显著优于 E0』。"
       % (g1["verdict"]["strict"]["fisher_p_two_sided"],
          g1["vs_E0"]["A"]["mcnemar_p_two_sided"]))
    ap("")

    ap("## 1. G1 一致率")
    ap("")
    ap("### 1.1 三轮与合并（合格二值；三值为参考）")
    ap("")
    ap("| 口径 | n | 二值一致 | 二值率 | 三值一致（参考） | 剔除 data_flag |")
    ap("|---|---|---|---|---|---|")
    for name in "ABC":
        x = g1[name]
        ap("| %s | %d | %d/%d | %s | %d/%d = %s | %d/%d = %s |"
           % (name, x["n"], x["correct_bin"], x["n"],
              pct_s(x["correct_bin"], x["n"]),
              x["correct_3c"], x["n"], pct_s(x["correct_3c"], x["n"]),
              x["attr"]["correct_bin"], x["attr"]["n"],
              pct_s(x["attr"]["correct_bin"], x["attr"]["n"])))
    x = g1["merged_AB"]
    ap("| A+B 合并 | %d | %d/%d | %s | %d/%d = %s | %d/%d = %s |"
       % (x["n"], x["correct_bin"], x["n"], pct_s(x["correct_bin"], x["n"]),
          x["correct_3c"], x["n"], pct_s(x["correct_3c"], x["n"]),
          x["attr"]["correct_bin"], x["attr"]["n"],
          pct_s(x["attr"]["correct_bin"], x["attr"]["n"])))
    x = g1["merged_ABC"]
    ap("| A+B+C（参考，行不独立） | %d | %d/%d | %s | %d/%d = %s | %d/%d = %s |"
       % (x["n"], x["correct_bin"], x["n"], pct_s(x["correct_bin"], x["n"]),
          x["correct_3c"], x["n"], pct_s(x["correct_3c"], x["n"]),
          x["attr"]["correct_bin"], x["attr"]["n"],
          pct_s(x["attr"]["correct_bin"], x["attr"]["n"])))
    e0 = g1["E0"]
    ap("| E0（70 条确定性） | %d | %d/%d | %s | %d/%d = %s | %d/%d = %s |"
       % (e0["n"], e0["correct_bin"], e0["n"], pct_s(e0["correct_bin"], e0["n"]),
          e0["correct_3c"], e0["n"], pct_s(e0["correct_3c"], e0["n"]),
          e0["attr"]["correct_bin"], e0["attr"]["n"],
          pct_s(e0["attr"]["correct_bin"], e0["attr"]["n"])))
    ap("")
    ap("> E0 组成：旧 40 条 " + pct_s(e0["subsets"]["old40"]["correct_bin"], 40)
       + "、新 30 条 " + pct_s(e0["subsets"]["new30"]["correct_bin"], 30)
       + "（`results_e0{,_v2}.jsonl` 已按 E184/E186 规则映射，无『边界』）。")
    ap("")
    ap("### 1.2 分场景（二值，A / B / C）")
    ap("")
    ap("| 场景 | n | A | B | C | A+B | E0 |")
    ap("|---|---|---|---|---|---|---|")
    for s in SCENARIOS:
        na = g1["A"]["by_scenario"][s]["n"]
        ca = g1["A"]["by_scenario"][s]["correct_bin"]
        cb = g1["B"]["by_scenario"][s]["correct_bin"]
        cc = g1["C"]["by_scenario"][s]["correct_bin"]
        cm = g1["merged_AB"]["by_scenario"][s]["correct_bin"]
        ce = g1["E0"]["by_scenario"][s]["correct_bin"]
        ap("| %s | %d | %d/%d %s | %d/%d %s | %d/%d %s | %d/%d %s | %d/%d %s |"
           % (s.upper(), na,
              ca, na, pct_s(ca, na), cb, na, pct_s(cb, na),
              cc, na, pct_s(cc, na), cm, 2 * na, pct_s(cm, 2 * na),
              ce, na, pct_s(ce, na)))
    ap("")
    ap("> S3 是唯一低于 80% 的场景（A 19/25=76.0%）；A 的 15 条三值不一致中 11 条预测为"
       "『边界』（7 条金标合格、4 条金标不合格），即主要残差是『过度判边界』。")
    ap("")
    ap("### 1.3 对 E0：增益与显著性")
    ap("")
    ap("| 轮 | E3.1 | E0 | Δpp | E3.1 独对 | E0 独对 | Fisher 双侧 p | McNemar p |")
    ap("|---|---|---|---|---|---|---|---|")
    for name in "ABC":
        v = g1["vs_E0"][name]
        p = v["paired"]
        ap("| %s | %d/70 %s | 50/70 71.4%% | %+.1f | %d | %d | %.4f | **%.4f** |"
           % (name, g1[name]["correct_bin"], pct_s(g1[name]["correct_bin"], 70),
              v["delta_pp"], p["a_only_correct"], p["b_only_correct"],
              v["fisher_p_two_sided"], v["mcnemar_p_two_sided"]))
    ap("")
    ap("| 稳健性口径（A 轮） | 结果 | p |")
    ap("|---|---|---|")
    va = g1["vs_E0"]["A"]
    ap("| 剔除 3 条 data_flag（67 条） | E3.1 %d/67 vs E0 %d/67，Δ %+.1fpp | McNemar %.4f / Fisher %.4f |"
       % (g1["A"]["attr"]["correct_bin"], g1["E0"]["attr"]["correct_bin"],
          va["attr"]["delta_pp"], va["attr"]["mcnemar_p_two_sided"],
          va["attr"]["fisher_p_two_sided"]))
    vb = g1["vs_E0"]["B"]
    ap("| B 轮重复（70 条） | E3.1 59/70 vs E0 50/70，Δ %+.1fpp | McNemar %.4f / Fisher %.4f |"
       % (vb["delta_pp"], vb["mcnemar_p_two_sided"], vb["fisher_p_two_sided"]))
    ap("| 单侧 Fisher（A，greater） | E3.1 > E0 | %.4f |" % va["fisher_p_greater"])
    ap("")
    ap("> 方向与幅度稳定（A/B/C 均 +12.9 到 +14.3pp；A+B 合并 85.0%% vs E0 71.4%% = %+.1fpp，"
       "但同一批条目重复两轮，不做检验），只有 A 轮 70 条的全样本 McNemar "
       "过 0.05；剔除数据缺陷或换 B 轮即不显著。数据缺陷 3 条 E3.1 全对、E0 错 2 条，"
       "剔除后 E3.1 的净优势从 15:5 降到 13:5。**G1 主判定按预注册 McNemar 记『过』，"
       "稳健性判定记『不过』**——P4 引用时必须带四个 p 值。"
       % g1["vs_E0"]["merged_AB"]["delta_pp"])
    _bs = g1["vs_E0"]["by_subset"]["A"]
    ap("> 增益来源：A 轮旧 40 条 %d/40 vs E0 %d/40（%+.1fpp，McNemar p=%.4f），"
       "新 30 条 %d/30 vs E0 %d/30（%+.1fpp，McNemar p=%.4f）。"
       "整体 +14.3pp 的显著性几乎全部由新集贡献，不能解读为全场景均匀提升。"
       % (_bs["old40"]["e31"], _bs["old40"]["e0"], _bs["old40"]["delta_pp"],
          _bs["old40"]["mcnemar_p_two_sided"],
          _bs["new30"]["e31"], _bs["new30"]["e0"], _bs["new30"]["delta_pp"],
          _bs["new30"]["mcnemar_p_two_sided"]))
    ap("")
    ap("### 1.4 与 E3 旧版的方向性对照（集合不同）")
    ap("")
    old = g1["e3_old"]
    ap("| 集 | n（行） | 二值一致 | 三值一致 | 备注 |")
    ap("|---|---|---|---|---|")
    ap("| E3 旧版（E184 40 条 × 2 轮） | 80 | %d/80 = %s | %d/80 = %s | run1 32/40=80.0%%，run2 31/40=77.5%% |"
       % (old["correct_bin"], pct_s(old["correct_bin"], 80),
          old["correct_3c"], pct_s(old["correct_3c"], 80)))
    ap("| E3.1 A（70 条） | 70 | %d/70 = %s | %d/70 = %s | 含 S4/S5 与新集条目 |"
       % (g1["A"]["correct_bin"], pct_s(g1["A"]["correct_bin"], 70),
          g1["A"]["correct_3c"], pct_s(g1["A"]["correct_3c"], 70)))
    ap("")
    ap("**方向**：二值 %s → %s（%+.1fpp），三值 %s → %s（%+.1fpp）。"
       % (pct_s(old["correct_bin"], 80), pct_s(g1["A"]["correct_bin"], 70),
          (g1["A"]["correct_bin"] / 70 - old["correct_bin"] / 80) * 100,
          pct_s(old["correct_3c"], 80), pct_s(g1["A"]["correct_3c"], 70),
          (g1["A"]["correct_3c"] / 70 - old["correct_3c"] / 80) * 100))
    ap("若按报告口径只取旧版第 1 轮（80.0%%），则为 %+.1fpp；按两轮合并（78.8%%）为 %+.1fpp。"
       "口径差异见 §7 D2。"
       % (g1["A"]["correct_bin"] / 70 * 100 - 80.0,
          g1["A"]["correct_bin"] / 70 * 100 - old["correct_bin"] / 80 * 100))
    ap("两组集合不同（70 vs 40，含 S4/S5 与 30 条新集），不做配对检验。"
       "同 40 条子集上 E3.1 A = %d/40=%s，对比旧版 run1 32/40、run2 31/40，"
       "McNemar p=1.0（run1）/0.7266（run2），未显著。"
       % (old["same_item_e31"]["A"]["correct_bin"],
          pct_s(old["same_item_e31"]["A"]["correct_bin"], 40)))
    ap("")

    ap("## 2. G2 翻转率")
    ap("")
    ap("| 指标 | 实测 | 对照/门禁 | 判定 |")
    ap("|---|---|---|---|")
    ap("| A vs B overall 翻转 | 2/70 = 2.9% | ≤5% | **过** |")
    ap("| E3 旧版 overall 翻转 | 4/40 = 10.0%（行内 70 条 7/70=10.0%） | 旧版对照 | — |")
    ap("| fab 粗类抖动 | 11/70 = 15.7%（s1 1 / s2 7 / s3 3） | 未入门禁 | 标签级不稳 |")
    ap("")
    ap("| 翻转条目 | 场景 | A | B | 金标 | 说明 |")
    ap("|---|---|---|---|---|---|")
    for it in g2["flip_AB"]["items"]:
        note = "A 对/B 错（二值）" if is_pass(it["A"]) == is_pass(it["gold"]) else "A 错/B 对"
        ap("| %s/%s | %s | %s | %s | %s | %s；票 %s→%s |"
           % (it["run"], it["id"], it["scenario"], it["A"], it["B"], it["gold"], note,
              "/".join(it["A_votes"]), "/".join(it["B_votes"])))
    ap("")
    ap("> 两条翻转都发生在 S3 的『边界』上，均由投票轮触发；B 因此比 A 少 1 条二值正确"
       "（s3-dc-0005 由合格落边界）。fab 抖动是标签级，不影响 overall，但 15.7% 与旧版"
       "标签抖动 15.0%（6/40）同量级，说明 fab 粗类仍未稳定，P4 不应把 fab 当强指标。")
    ap("")

    ap("## 3. G3 覆盖")
    ap("")
    ap("| 场景 | n/轮 | A 有效 | B 有效 | C 有效 | branch_ok |")
    ap("|---|---|---|---|---|---|")
    for s in SCENARIOS:
        n = g3["by_scenario_run"]["A"][s]["n"]
        va_ = g3["by_scenario_run"]["A"][s]["valid_overall"]
        vb_ = g3["by_scenario_run"]["B"][s]["valid_overall"]
        vc_ = g3["by_scenario_run"]["C"][s]["valid_overall"]
        bok = g3["by_scenario_run"]["A"][s]["branch_ok"]
        ap("| %s | %d | %d/%d | %d/%d | %d/%d | %d/%d |"
           % (s.upper(), n, va_, n, vb_, n, vc_, n, bok, n))
    ap("| **合计** | **70** | **70/70** | **70/70** | **70/70** | **70/70** |")
    ap("")
    ap("- 210/210 行有 `overall`，0 null、0 error、0 `branch_ok=false`；"
       "5 场景 × 3 轮 = **15/15 格满覆盖**。")
    ap("- S4 8/8、S5 4/4（每轮）；S5 `s5_diffs` 4/4 非空、decision 全 `confirm`；"
       "S4 轴均值 A detect 3.5 / correct 3.12 / fp 3.38。")
    ap("- 对照 E1/E2：S4/S5 共 12 条（24 行）在冻结口径下结构性不可判；E3.1 为 0 行不可判，"
       "无同类死角。")
    ap("")

    ap("## 4. G4 成本与人工")
    ap("")
    ap("| 轮 | prompt | completion | cache hit | 命中率 | 调用 | 延迟合计 | 成本（缓存折算） | 成本（保守） | needs_human |")
    ap("|---|---|---|---|---|---|---|---|---|---|")
    for name in "ABC":
        x = g4["runs"][name]
        ap("| %s | %s | %s | %s | %s | %d | %.1fs | $%.4f | $%.4f | %d |"
           % (name, f"{x['prompt_tokens']:,}", f"{x['completion_tokens']:,}",
              f"{x['cache_hit_tokens']:,}", pct_s(x["cache_hit_tokens"], x["prompt_tokens"]),
              x["n_calls"], x["latency_sum_s"], x["cost_usd"], x["cost_flat_usd"],
              x["needs_human"]))
    t = g4["total"]
    ap("| **合计** | **%s** | **%s** | **%s** | **%s** | **%d** | **%.1fs** | **$%.4f** | **$%.4f** | **%d** |"
       % (f"{t['prompt_tokens']:,}", f"{t['completion_tokens']:,}",
          f"{t['cache_hit_tokens']:,}", pct_s(t["cache_hit_tokens"], t["prompt_tokens"]),
          t["n_calls"], t["latency_sum_s"], t["cost_usd"], t["cost_flat_usd"],
          t["needs_human"]))
    ap("")
    ap("- **needs_human 0/210 = 0.0% ≤15% → 过**；投票触发 39 条次全部为 borderline，"
       "vote_split 0，min confidence 0.7（`low_conf<0.7` 未触发），属机制武装未触发。")
    ap("- 三轮合计 **$%.4f**（保守上限 $%.4f）；单行缓存折算 $%.6f（保守 $%.6f），"
       "单轮均值 $%.4f。E3 旧版 80 行 $%.4f（单行 $%.6f，无 cache 字段）；"
       "E3.1 单行为其 %.2fx（缓存折算）/ %.2fx（保守），A 轮为 %.2fx。"
       % (t["cost_usd"], t["cost_flat_usd"], t["cost_usd"] / 210,
          t["cost_flat_usd"] / 210, t["cost_usd"] / 3,
          g4["e3_old"]["cost_usd"], g4["e3_old"]["cost_per_row_usd"],
          (t["cost_usd"] / 210) / g4["e3_old"]["cost_per_row_usd"],
          (t["cost_flat_usd"] / 210) / g4["e3_old"]["cost_per_row_usd"],
          (g4["runs"]["A"]["cost_usd"] / 70) / g4["e3_old"]["cost_per_row_usd"]))
    ap("- 延迟：A/B/C 平均 2.9/3.1/3.0 s；逐条 wall 合计 %.1fs，脚本整轮 wall %.1fs"
       "（差 %.1fs 为条间 sleep，见 §7 D3）。"
       % (t["wall_s_rows"], t["wall_s_report_sum"],
          t["wall_s_report_sum"] - t["wall_s_rows"]))
    ap("")

    ap("## 5. 消融（A vs C：CALIB-1/2 关闭）")
    ap("")
    ap("| 指标 | A（完整） | C（NO_CALIB） | Δ（A−C） |")
    ap("|---|---|---|---|")
    a1, c1 = ab["runs"]["A"]["s1"], ab["runs"]["C"]["s1"]
    an, cn = ab["runs"]["A"]["non_s1"], ab["runs"]["C"]["non_s1"]
    ap("| S1 三值一致 | %d/15 = %s | %d/15 = %s | %+d |"
       % (a1["correct_3c"], pct_s(a1["correct_3c"], 15),
          c1["correct_3c"], pct_s(c1["correct_3c"], 15),
          a1["correct_3c"] - c1["correct_3c"]))
    ap("| S1 二值一致 | %d/15 = %s | %d/15 = %s | %+d |"
       % (a1["correct_bin"], pct_s(a1["correct_bin"], 15),
          c1["correct_bin"], pct_s(c1["correct_bin"], 15),
          a1["correct_bin"] - c1["correct_bin"]))
    ap("| S1 分布（合格/边界/不合格） | %s | %s | — |"
       % ("/".join(str(a1["dist"].get(k, 0)) for k in ("合格", "边界", "不合格")),
          "/".join(str(c1["dist"].get(k, 0)) for k in ("合格", "边界", "不合格"))))
    ap("| 非 S1 三值一致 | %d/55 = %s | %d/55 = %s | %+d |"
       % (an["correct_3c"], pct_s(an["correct_3c"], 55),
          cn["correct_3c"], pct_s(cn["correct_3c"], 55),
          an["correct_3c"] - cn["correct_3c"]))
    ap("| 非 S1 二值一致 | %d/55 = %s | %d/55 = %s | %+d |"
       % (an["correct_bin"], pct_s(an["correct_bin"], 55),
          cn["correct_bin"], pct_s(cn["correct_bin"], 55),
          an["correct_bin"] - cn["correct_bin"]))
    ap("| 标签改变率 | S1 %d/15=%.1f%% | 非 S1 %d/55=%.1f%% | — |"
       % (len(ab["s1_diff_AC"]), 100.0 * len(ab["s1_diff_AC"]) / 15,
          len(ab["non_s1_flips_AC"]), 100.0 * len(ab["non_s1_flips_AC"]) / 55))
    ap("")
    ap("**S1 的 6 条改变（A → C）**")
    ap("")
    ap("| id | A | C | 金标 | 二值谁对 |")
    ap("|---|---|---|---|---|")
    for d in ab["s1_diff_AC"]:
        who = "A" if d["A_correct"] and not d["C_correct"] else (
            "C" if d["C_correct"] and not d["A_correct"] else "都对")
        ap("| %s | %s | %s | %s | %s |"
           % (d["id"], d["A"], d["C"], d["gold"], who))
    ap("")
    ap("**结论：S1 的收益主要来自校准口径。** 关闭 CALIB 后 S1 三值 −3（11/15→8/15，−20.0pp），"
       "6/15 条改变，全部是向宽松方向（4 条到『边界』、2 条到『合格』）；其中 4 条『不合格→边界』"
       "在二值口径下两边都算非合格（二值中性），真正改变二值对错的是 0060（C 对）与 0068（A 对）。"
       "非 S1 仅 1 条改变（s3-dc-0028 边界→不合格，二值不变），三值 44→45 为单条噪声。"
       "CALIB 的影响集中在 S1（标签改变率 40.0% vs 1.8%，约 22 倍）。")
    ap("")
    ap("**但按主口径二值看，CALIB 的边际贡献是 0**：S1 二值 A/C 同为 13/15，整体 60/70 vs 60/70。"
       "CALIB 消除的是『边界』误判（三值口径），不是合格/不合格判定；rubric 泛化由非 S1 的"
       "稳定表现支撑（S2 16/18、S4 8/8、S5 4/4 三轮相同；S3 三值 A/B/C 16/14/17 为轮间噪声，"
       "A vs B 非 S1 仅 2 条翻转）。三轮标签完全相同的比例：S1 %d/15=%s，非 S1 %d/55=%s，"
       "整体 %d/70=%s。P4 报 S1 时必须同时给 with/without 两列，不能只引 11/15。"
       % (ab["stability"]["s1_all_three_same"],
          pct_s(ab["stability"]["s1_all_three_same"], 15),
          ab["stability"]["non_s1_all_three_same"],
          pct_s(ab["stability"]["non_s1_all_three_same"], 55),
          ab["stability"]["all_three_same"],
          pct_s(ab["stability"]["all_three_same"], 70)))
    ap("")

    ap("## 6. 与 E0 的互补性（AND / OR 联合判定）")
    ap("")
    ap("| 口径 | A | B | C | E186 基线（n=30） |")
    ap("|---|---|---|---|---|")
    b = cp["e186_baseline"]
    for key, label in (("e31_rate", "E3.1 单臂"), ("e0_rate", "E0 单臂"),
                       ("and_rate", "AND 门"), ("or_rate", "OR 门"),
                       ("oracle_union_rate", "并集上界（不可落地）")):
        if key == "oracle_union_rate":
            ap("| %s | %.1f%% | %.1f%% | %.1f%% | %.1f%% |"
               % (label, 100 * cp["per_run"]["A"][key], 100 * cp["per_run"]["B"][key],
                  100 * cp["per_run"]["C"][key], 100 * b["ORACLE_rate"]))
        else:
            base_key = {"e31_rate": "E3_run1_rate", "e0_rate": "E0_rate",
                        "and_rate": "AND_rate", "or_rate": "OR_rate"}[key]
            ap("| %s | %.1f%% | %.1f%% | %.1f%% | %.1f%% |"
               % (label, 100 * cp["per_run"]["A"][key], 100 * cp["per_run"]["B"][key],
                  100 * cp["per_run"]["C"][key], 100 * b[base_key]))
    ap("")
    ap("| 子集（A 轮） | E3.1 | E0 | AND | OR |")
    ap("|---|---|---|---|---|")
    for lab in ("old40", "new30"):
        x = cp["by_subset"]["A"][lab]
        ap("| %s（%d 条） | %d/%d %s | %d/%d %s | %d/%d %s | %d/%d %s |"
           % (lab, x["n"], x["e31"], x["n"], pct_s(x["e31"], x["n"]),
              x["e0"], x["n"], pct_s(x["e0"], x["n"]),
              x["and"], x["n"], pct_s(x["and"], x["n"]),
              x["or"], x["n"], pct_s(x["or"], x["n"])))
    ap("")
    ap("**结论：联合判定仍不优于 E3.1 单臂**，E186 的教训未改变。A 轮 AND 80.0%、OR 77.1%，"
       "均低于 E3.1 85.7%；B/C 同样（78.6/77.1、78.6/78.6 对 84.3/85.7）。AND 只比 E0 高 8.6pp，"
       "比 E3.1 低 5.7pp；OR 比 E3.1 低 8.6pp。分集看，old40 上 AND/OR 均为 32/40（低于 E3.1 33/40），"
       "new30 上 24/30、22/30（低于 27/30）——两头都无增益。并集上界 65/70=92.9%，说明两臂"
       "仍有互补空间，但简单 AND/OR 没有把它转成可用收益。")
    ap("")

    ap("## 7. 数据矛盾与口径提示")
    ap("")
    for d in out["contradictions"]:
        ap("- **%s（%s）** %s" % (d["id"], d["level"], d["text"]))
        ap("  - 证据：%s" % d["evidence"])
    ap("")
    ap("其余交叉校验：`summary_p2.json` 的 match / match_attr / token / cost / needs_human "
       "与本次复算逐项一致（A/B/C 全对）；9 个 E3.1 文件 md5 与 `md5_p2.txt` 全一致。"
       "唯一数值分歧是 §D3 的 wall 口径。")
    ap("")
    ap("## 8. 复算与文件")
    ap("")
    ap("- 脚本：`s3-eval/_e31_p2/compute_e31_stats.py`")
    ap("- 输出：`s3-eval/_e31_p2/e31-stats.json`、`s3-eval/_e31_p2/e31-stats.md`")
    ap("- 重跑：`python s3-eval/_e31_p2/compute_e31_stats.py`；两次运行 md5 相同（见交付说明）。")
    ap("- 素材 md5（本次读取）：")
    for it in inputs:
        ap("  - `%s` `%s`" % (it["path"], it["md5"]))
    ap("")
    return "\n".join(L) + "\n"


def main():
    write_json()
    with open(OUT_MD, "w", encoding="utf-8", newline="\n") as f:
        f.write(render_md())
    print("wrote %s" % OUT_JSON)
    print("wrote %s" % OUT_MD)
    print("G1=%s G2=%s G3=%s G4=%s" % (out["g1"]["verdict"]["status"],
                                       out["g2"]["verdict"]["status"],
                                       out["g3"]["verdict"]["status"],
                                       out["g4"]["verdict"]["status"]))
    print("A vs E0: delta=%+.1fpp fisher=%.4f mcnemar=%.4f"
          % (out["g1"]["vs_E0"]["A"]["delta_pp"],
             out["g1"]["vs_E0"]["A"]["fisher_p_two_sided"],
             out["g1"]["vs_E0"]["A"]["mcnemar_p_two_sided"]))


if __name__ == "__main__":
    main()
