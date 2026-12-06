# -*- coding: utf-8 -*-
"""E198 A1 A/B 汇总：E0 v5 双口径 + judge 双口径 + 成本，产出 markdown 表。

输入（全部离线，不调引擎、不调 API）：
  _e197_v5/live-revC/                  baseline 产物（rev-C，复用，不重跑）
  _e198plus/a1_ab/runs_ab/             变体产物（AB，71 条）
  _e197_v5/judge/judge_all.jsonl       base × judge v2（历史结果，复用）
  _e198plus/a1_ab/judge_ab_v2.jsonl    AB   × judge v2
  _e198plus/a1_ab/judge_revc_v3.jsonl  base × judge v3（只重判，不跑模型）
输出：
  _e198plus/a1_ab/ab_e0_table.md      全量 E0 严格/宽松 + A1 岱岳子集
  _e198plus/a1_ab/ab_judge_table.md   judge 表（岱岳 20 逐条 + 全量汇总）
  _e198plus/a1_ab/v3_tables.md        rubric v3 对照表（解读体 0/15 → ?；非解读体退化检查）
  _e198plus/a1_ab/ab_summary.json     机器可读汇总
"""
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))

import assert_v5 as A  # noqa: E402

RUNS = {
    "base": ROOT / "_e197_v5" / "live-revC",
    "ab": HERE / "runs_ab",
}
JUDGE = {
    ("base", "v2"): ROOT / "_e197_v5" / "judge" / "judge_all.jsonl",
    ("ab", "v2"): HERE / "judge_ab_v2.jsonl",
    ("base", "v3"): HERE / "judge_revc_v3.jsonl",
    ("ab", "v3"): HERE / "judge_ab_v3.jsonl",
    ("base", "v3hint"): HERE / "judge_revc_v3_hint.jsonl",
    ("base", "v2hint"): ROOT / "_e197_v5" / "judge" / "judge_all_daiyue_stylehint.jsonl",
}
ORIGIN_ORDER = ["daiyue", "decheng", "lixia", "chiping"]
STYLE_OF_ORIGIN = {"daiyue": "确定体", "decheng": "叙事体", "lixia": "解读体", "chiping": "议程体"}
THRESHOLD = 73.3


def load_jsonl(p: Path):
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def rate(rows, key="overall"):
    n = len(rows)
    if not n:
        return 0, 0.0
    k = sum(1 for r in rows if r.get(key) == "合格")
    return k, 100.0 * k / n


def e0_stats(rows):
    n = len(rows)
    ps = sum(1 for r in rows if r.get("verdict_strict") == "pass")
    pl = sum(1 for r in rows if r.get("verdict_loose") == "pass")
    return {"n": n,
            "strict": f"{ps}/{n} = {100.0 * ps / n:.1f}%" if n else "-",
            "loose": f"{pl}/{n} = {100.0 * pl / n:.1f}%" if n else "-",
            "strict_rate": 100.0 * ps / n if n else 0.0,
            "loose_rate": 100.0 * pl / n if n else 0.0}


def cost_of(rows):
    wall = sum(float(r.get("elapsed_s") or 0) for r in rows)
    steps = sum(int(r.get("steps") or 0) for r in rows)
    checks = sum(int(r.get("checks") or 0) for r in rows)
    chars = sum(int(r.get("final_chars") or 0) for r in rows)
    return {"n": len(rows), "wall_s": round(wall, 1), "wall_min": round(wall / 60, 2),
            "steps": steps, "checks": checks, "chars": chars,
            "s_per_item": round(wall / max(1, len(rows)), 2)}


def main() -> int:
    items = A.load_items()
    scored = {k: A.score_runs(v, items) for k, v in RUNS.items()}
    by = {k: {r["id"]: r for r in v} for k, v in scored.items()}

    # ---------------- 1) E0 表
    L = ["# E0 v5 双口径：rev-C（baseline） vs AB 变体", "",
         "| 口径 | baseline rev-C | AB 变体 | Δ |", "|---|---|---|---|"]
    tot = {k: e0_stats(v) for k, v in scored.items()}
    for lab, key in (("全量 71 严格", "strict"), ("全量 71 宽松", "loose")):
        b, a = tot["base"][key], tot["ab"][key]
        rate_b = tot["base"]["strict_rate" if key == "strict" else "loose_rate"]
        rate_a = tot["ab"]["strict_rate" if key == "strict" else "loose_rate"]
        L.append(f"| {lab} | {b} | {a} | {rate_a - rate_b:+.1f}pp |")
    L += ["", "## 按 origin（体例）拆分", "",
          "| origin | 体例 | n | 严格 base→ab | 宽松 base→ab |",
          "|---|---|---|---|---|"]
    e0_origin = {}
    for o in ORIGIN_ORDER:
        rb = [r for r in scored["base"] if r.get("origin") == o]
        ra = [r for r in scored["ab"] if r.get("origin") == o]
        sb, sa = e0_stats(rb), e0_stats(ra)
        e0_origin[o] = {"base": sb, "ab": sa}
        L.append(f"| {o} | {STYLE_OF_ORIGIN[o]} | {len(rb)} | {sb['strict']} → {sa['strict']} "
                 f"| {sb['loose']} → {sa['loose']} |")
    # 岱岳 20 是 A1 主口径
    dyB = [r for r in scored["base"] if r.get("origin") == "daiyue"]
    dyA = [r for r in scored["ab"] if r.get("origin") == "daiyue"]
    L += ["", "## A1 主口径子集（岱岳 20）", "",
          f"- baseline：严格 {e0_stats(dyB)['strict']}、宽松 {e0_stats(dyB)['loose']}",
          f"- AB 变体：严格 {e0_stats(dyA)['strict']}、宽松 {e0_stats(dyA)['loose']}", ""]
    # 逐条
    L += ["| id | base 严格 | base 宽松 | base 信号 | ab 严格 | ab 宽松 | ab 信号 | 字数 base→ab |",
          "|---|---|---|---|---|---|---|---|"]
    for pid in sorted(p for p in by["base"] if items[p].get("origin") == "daiyue"):
        b = by["base"].get(pid, {})
        a = by["ab"].get(pid, {})
        L.append(f"| {pid} | {b.get('verdict_strict')} | {b.get('verdict_loose')} "
                 f"| {b.get('signals_strict')} | {a.get('verdict_strict')} "
                 f"| {a.get('verdict_loose')} | {a.get('signals_strict')} "
                 f"| {b.get('final_chars')}→{a.get('final_chars')} |")
    (HERE / "ab_e0_table.md").write_text("\n".join(L) + "\n", encoding="utf-8")

    # ---------------- 2) judge 表
    jb_v2 = load_jsonl(JUDGE[("base", "v2")])
    ja_v2 = load_jsonl(JUDGE[("ab", "v2")])
    jb_v3 = load_jsonl(JUDGE[("base", "v3")])
    ja_v3 = load_jsonl(JUDGE[("ab", "v3")])
    J = {"base_v2": jb_v2, "ab_v2": ja_v2, "base_v3": jb_v3, "ab_v3": ja_v3}

    def jstats(rows, origin=None):
        if origin:
            rows = [r for r in rows if r.get("origin") == origin]
        n = len(rows)
        k, pct = rate(rows)
        bd = sum(1 for r in rows if r.get("overall") == "边界")
        ng = sum(1 for r in rows if r.get("overall") == "不合格")
        return {"n": n, "pass": k, "boundary": bd, "fail": ng,
                "rate": round(pct, 1), "label": f"{k}/{n} = {pct:.1f}%"}

    L = ["# judge 表：A1 A/B（岱岳 20）+ 全量 71", "",
         "口径：judge 合格率（合格/20），历史门控线 **73.3%**。基线 rev-C 结果复用，不重跑。",
         "", "## 岱岳 20（A1 主口径）", "",
         "| 判分 | n | 合格 | 边界 | 不合格 | 合格率 | 对 73.3% |",
         "|---|---|---|---|---|---|---|"]
    for tag, rows in (("baseline rev-C × judge v2", jb_v2), ("AB 变体 × judge v2", ja_v2),
                      ("baseline rev-C × judge v3（只重判）", jb_v3),
                      ("AB 变体 × judge v3（只重判）", ja_v3)):
        s = jstats(rows, "daiyue")
        L.append(f"| {tag} | {s['n']} | {s['pass']} | {s['boundary']} | {s['fail']} "
                 f"| {s['rate']}% | {'达标' if s['rate'] >= THRESHOLD else '未达标'} |")
    L += ["", "## 全量 71（按 origin）", "",
          "| origin | 体例 | n | base×v2 | ab×v2 | base×v3 | ab×v3 |",
          "|---|---|---|---|---|---|---|"]
    for o in ORIGIN_ORDER:
        cells = [jstats(J[k], o)["label"] for k in ("base_v2", "ab_v2", "base_v3", "ab_v3")]
        n = jstats(jb_v2, o)["n"]
        L.append(f"| {o} | {STYLE_OF_ORIGIN[o]} | {n} | " + " | ".join(cells) + " |")
    cells = [jstats(J[k])["label"] for k in ("base_v2", "ab_v2", "base_v3", "ab_v3")]
    L.append("| **合计** | 5 体例 | 71 | " + " | ".join(cells) + " |")

    # 岱岳逐条 A/B
    L += ["", "## 岱岳 20 逐条 A/B（judge v2 两边 + E0 严格）", "",
          "| id | base judge v2 | ab judge v2 | 翻转 | base 轴分 | ab 轴分 | 字数 base→ab |",
          "|---|---|---|---|---|---|---|"]
    jbm = {r["id"]: r for r in jb_v2}
    jam = {r["id"]: r for r in ja_v2}
    flips = {"转合格": 0, "掉合格": 0, "边界→合格": 0, "不合格→合格": 0}
    for pid in sorted(p for p in jbm if items[p].get("origin") == "daiyue"):
        b = jbm.get(pid, {})
        a = jam.get(pid, {})
        ob, oa = b.get("overall"), a.get("overall")
        mark = "—"
        if ob != "合格" and oa == "合格":
            mark = f"**↑ {ob}→合格**"
            flips["转合格"] += 1
            flips["边界→合格" if ob == "边界" else "不合格→合格"] += 1
        elif ob == "合格" and oa != "合格":
            mark = f"**↓ 合格→{oa}**"
            flips["掉合格"] += 1
        L.append(f"| {pid} | {ob} | {oa} | {mark} "
                 f"| {json.dumps(b.get('scores'), ensure_ascii=False)} "
                 f"| {json.dumps(a.get('scores'), ensure_ascii=False)} "
                 f"| {by['base'].get(pid, {}).get('final_chars')}→"
                 f"{by['ab'].get(pid, {}).get('final_chars')} |")
    L += ["", f"- 翻转：{json.dumps(flips, ensure_ascii=False)}", ""]
    (HERE / "ab_judge_table.md").write_text("\n".join(L) + "\n", encoding="utf-8")

    # ---------------- 3) rubric v3 对照表
    L = ["# rubric v3 草案对照（只重判 rev-C 的 71 条输出，不跑模型）", "",
         "判分对象固定为 rev-C 产物，唯一变量是 rubric（v2 → v3）。", "",
         "## 表 1：解读体 0/15 → ?（v3 的目标场景）", "",
         "| 口径 | n | 合格 | 边界 | 不合格 | 合格率 |", "|---|---|---|---|---|---|"]
    hint = load_jsonl(JUDGE[("base", "v3hint")])
    for tag, rows in (("v2（基线）", jb_v2), ("v3 草案", jb_v3),
                      ("v3 + style-hint（敏感性：把体例直接告诉 judge）", hint)):
        s = jstats(rows, "lixia")
        if not s["n"]:
            L.append(f"| {tag} | 0 | — | — | — | （无该口径产物） |")
            continue
        L.append(f"| {tag} | {s['n']} | {s['pass']} | {s['boundary']} | {s['fail']} | {s['rate']}% |")
    L += ["", "### 解读体逐条（structure 轴变化是唯一机制）", "",
          "| id | v2 overall | v2 structure | v3 overall | v3 structure | 翻转 |",
          "|---|---|---|---|---|---|"]
    b3 = {r["id"]: r for r in jb_v3}
    for pid in sorted(p for p in jbm if items[p].get("origin") == "lixia"):
        b = jbm.get(pid, {})
        a = b3.get(pid, {})
        sb = (b.get("scores") or {}).get("structure")
        sa = (a.get("scores") or {}).get("structure")
        mark = "—"
        if b.get("overall") != "合格" and a.get("overall") == "合格":
            mark = f"**↑ {b.get('overall')}→合格**"
        elif b.get("overall") == "合格" and a.get("overall") != "合格":
            mark = f"**↓ 合格→{a.get('overall')}**"
        L.append(f"| {pid} | {b.get('overall')} | {sb} | {a.get('overall')} | {sa} | {mark} |")

    L += ["", "## 表 2：非解读体是否退化（≥5pp 下降 → 建议不升 v3）", "",
          "| 体例 | origin | n | v2 合格率 | v3 合格率 | Δ(pp) | 判定 |",
          "|---|---|---|---|---|---|---|"]
    degrade = False
    detail = {}
    for o in ("daiyue", "decheng", "chiping"):
        s2 = jstats(jb_v2, o)
        s3 = jstats(jb_v3, o)
        d = round(s3["rate"] - s2["rate"], 1)
        verdict = "**退化，建议不升**" if d <= -5.0 else ("提升" if d >= 5.0 else "持平")
        if d <= -5.0:
            degrade = True
        detail[o] = {"v2": s2["rate"], "v3": s3["rate"], "delta": d}
        L.append(f"| {STYLE_OF_ORIGIN[o]} | {o} | {s2['n']} | {s2['rate']}% | {s3['rate']}% "
                 f"| {d:+.1f} | {verdict} |")
    tot2, tot3 = jstats(jb_v2), jstats(jb_v3)
    d_all = round(tot3["rate"] - tot2["rate"], 1)
    L.append(f"| **全量** | 5 体例 | 71 | {tot2['rate']}% | {tot3['rate']}% | {d_all:+.1f} | "
             f"{'**退化，建议不升**' if d_all <= -5.0 else '不退化'} |")
    L += ["", "## 表 3：非解读体逐条翻转（退化来源定位）", "",
          "| id | 体例 | v2 | v3 | 翻转 |", "|---|---|---|---|---|"]
    n_down = 0
    for pid in sorted(p for p in jbm if items[p].get("origin") != "lixia"):
        b = jbm.get(pid, {})
        a = b3.get(pid, {})
        ob, oa = b.get("overall"), a.get("overall")
        if ob == oa:
            continue
        mark = f"↑ {ob}→{oa}" if oa == "合格" else f"↓ {ob}→{oa}"
        n_down += 1 if (ob == "合格" and oa != "合格") else 0
        L.append(f"| {pid} | {items[pid].get('origin')} | {ob} | {oa} | {mark} |")
    L += ["", f"- 非解读体共有 {n_down} 条从合格掉出。", ""]
    (HERE / "v3_tables.md").write_text("\n".join(L) + "\n", encoding="utf-8")

    # ---------------- 4) 成本 + JSON 汇总
    cost = {k: cost_of(v) for k, v in scored.items()}
    jcost = {}
    for k in ("base_v2", "ab_v2", "base_v3", "ab_v3"):
        rows = J[k]
        if not rows:
            continue
        pt = sum(int(r.get("prompt_tokens") or 0) for r in rows)
        ct = sum(int(r.get("completion_tokens") or 0) for r in rows)
        jcost[k] = {"calls": len(rows), "prompt_tokens": pt, "completion_tokens": ct,
                    "elapsed_s": round(sum(float(r.get("latency_ms") or 0) for r in rows) / 1000, 1)}
    summary = {
        "threshold_pct": THRESHOLD,
        "daiyue_judge": {k: jstats(J[k], "daiyue") for k in J if J[k]},
        "all_judge": {k: jstats(J[k]) for k in J if J[k]},
        "by_origin_v2": {o: jstats(jb_v2, o) for o in ORIGIN_ORDER},
        "by_origin_v3": {o: jstats(jb_v3, o) for o in ORIGIN_ORDER},
        "v3_noninterp_delta": detail,
        "v3_degrade": degrade,
        "e0": {"total": tot, "daiyue": {"base": e0_stats(dyB), "ab": e0_stats(dyA)},
               "by_origin": e0_origin},
        "cost_runner": cost, "cost_judge": jcost,
        "flips_daiyue": flips,
    }
    (HERE / "ab_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("daiyue_judge", "v3_noninterp_delta",
                                              "v3_degrade", "cost_runner", "flips_daiyue")},
                     ensure_ascii=False, indent=2))
    print("\n写出：ab_e0_table.md / ab_judge_table.md / v3_tables.md / ab_summary.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
