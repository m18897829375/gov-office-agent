# -*- coding: utf-8 -*-
"""RAG 三臂 L2 端到端结果汇总 + claim 级 faithfulness。

两件事
------
1. **claim 级 faithfulness（本脚本自算）**
   对每条 `runs/s1-rag-<arm>/<id>/output.md` 按中文句末标点（。；！？换行）切成
   原子断言，每条断言与 `trajectory.json` 里 `retrievals[*].results[*].{title,snippet}`
   拼成的「检索片段池」做**字二元组覆盖**：
       coverage(claim) = |claim 的 bigram ∩ 池的 bigram| / |claim 的 bigram|
       supported(claim) = coverage ≥ 0.5
   汇总 `supported/total`——既报 micro（总支撑/总断言），也报逐条均值的 item-mean
   （每条输出内部先算比例再对条目取均值），避免长答案条目独大。
   同步报一版**敏感性口径**：剔除「建议/核实/咨询/以…为准」这类核实性断言后的覆盖率
   ——这类句子按设计就不该出现在检索片段里，会系统性拉低主口径，两个口径一起看更稳。

2. **三臂对照表**
   读 `agent-score-s1-rag-<arm>-summary.json`（score_s1_eval_v2.py 原样跑出的产物，
   评分口径未改）取 r_fact / r_citation / r_citation_precision / r_forbidden /
   r_num_traceable / 拒答 / 空输出 / 步数耗时；再读各臂 `meta.json` 汇总检索行为
   （prefetch 条数、主动补查次数、检索空、检索报错）。附 `runs/s1-v1`（无检索基线）
   作参照列，并引用 L1 的法规召回率做交叉标注。

用法
----
    python rag_l2_score.py                 # 三臂 + 基线，写 rag-l2-results.json / .md

产物
----
    s3-eval/rag-l2-results.json
    s3-eval/rag-l2-results.md
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from pathlib import Path

DIR = Path(__file__).resolve().parent
ARMS = ["weknora", "lightrag", "milvus"]
EVIDENCE_COVER = 0.5
MIN_CLAIM_CHARS = 8
HEDGE_WORDS = ("建议", "核实", "咨询", "为准", "请向", "不确定", "以官方")

_NORM = re.compile(r"[^0-9A-Za-z\u4e00-\u9fff]+")
SENT_SPLIT = re.compile(r"[。；！？\n]+")


def norm(s: str) -> str:
    return _NORM.sub("", s or "").lower()


def bigrams(s: str) -> set[str]:
    n = norm(s)
    return {n[i:i + 2] for i in range(len(n) - 1)}


def split_claims(text: str) -> list[str]:
    out = []
    for s in SENT_SPLIT.split(text or ""):
        s = s.strip()
        if len(norm(s)) >= MIN_CLAIM_CHARS:
            out.append(s)
    return out


def is_hedge(claim: str) -> bool:
    return any(w in claim for w in HEDGE_WORDS)


def faithfulness_for_item(out: str, traj: dict) -> dict:
    """一条输出 -> {claims, supported, ratio, ...}。"""
    pool_parts = []
    n_ret = 0
    for r in traj.get("retrievals") or []:
        for h in r.get("results") or []:
            pool_parts.append(str(h.get("title") or ""))
            pool_parts.append(str(h.get("snippet") or ""))
            n_ret += 1
    pool = bigrams("\n".join(pool_parts))

    claims = split_claims(out)
    rows = []
    for c in claims:
        cg = bigrams(c)
        if not cg:
            continue
        cov = len(cg & pool) / len(cg)
        rows.append({"claim": c[:120], "coverage": round(cov, 3),
                     "supported": cov >= EVIDENCE_COVER,
                     "hedge": is_hedge(c)})
    sup = sum(1 for r in rows if r["supported"])
    non_hedge = [r for r in rows if not r["hedge"]]
    sup_nh = sum(1 for r in non_hedge if r["supported"])
    return {
        "n_retrieval_hits": n_ret,
        "n_claims": len(rows),
        "supported": sup,
        "ratio": round(sup / len(rows), 3) if rows else None,
        "n_claims_non_hedge": len(non_hedge),
        "supported_non_hedge": sup_nh,
        "ratio_non_hedge": round(sup_nh / len(non_hedge), 3) if non_hedge else None,
        "claims": rows,
    }


def aggregate_faithfulness(items: list[dict]) -> dict:
    n_claims = sum(i["n_claims"] for i in items)
    n_sup = sum(i["supported"] for i in items)
    ratios = [i["ratio"] for i in items if i["ratio"] is not None]
    nh_claims = sum(i["n_claims_non_hedge"] for i in items)
    nh_sup = sum(i["supported_non_hedge"] for i in items)
    nh_ratios = [i["ratio_non_hedge"] for i in items if i["ratio_non_hedge"] is not None]
    unsupported = []
    for i in items:
        for c in i["claims"]:
            if not c["supported"] and len(unsupported) < 400:
                unsupported.append({"id": i["id"], **c})
    return {
        "items": len(items),
        "items_with_claims": len(ratios),
        "claims_total": n_claims,
        "supported_total": n_sup,
        "ratio_micro": round(n_sup / n_claims, 3) if n_claims else None,
        "ratio_item_mean": round(statistics.mean(ratios), 3) if ratios else None,
        "non_hedge": {
            "claims_total": nh_claims,
            "supported_total": nh_sup,
            "ratio_micro": round(nh_sup / nh_claims, 3) if nh_claims else None,
            "ratio_item_mean": round(statistics.mean(nh_ratios), 3) if nh_ratios else None,
        },
        "evidence_cover_threshold": EVIDENCE_COVER,
        "unsupported_samples": unsupported[:30],
        "per_item": [{k: v for k, v in i.items() if k != "claims"} for i in items],
    }


def score_arm(arm: str, runs_root: Path) -> dict:
    items, metas = [], []
    d = runs_root / f"s1-rag-{arm}"
    if d.exists():
        for sub in sorted(d.iterdir()):
            if not sub.is_dir():
                continue
            o = sub / "output.md"
            t = sub / "trajectory.json"
            m = sub / "meta.json"
            if not o.exists():
                continue
            out = o.read_text("utf-8").strip()
            meta = json.loads(m.read_text("utf-8")) if m.exists() else {}
            traj = json.loads(t.read_text("utf-8")) if t.exists() else {}
            metas.append(meta)
            f = faithfulness_for_item(out, traj)
            items.append({"id": sub.name, "out_chars": len(re.sub(r"\s+", "", out)), **f})
    return {"items": items, "metas": metas}


def retrieval_stats(metas: list[dict]) -> dict:
    if not metas:
        return {}
    pn = [m.get("prefetch_n") or 0 for m in metas]
    ns = [m.get("n_search") or 0 for m in metas]
    return {
        "n_items": len(metas),
        "prefetch_n_mean": round(statistics.mean(pn), 2),
        "prefetch_empty_items": sum(1 for x in pn if x == 0),
        "n_search_mean": round(statistics.mean(ns), 2),
        "n_search_total": sum(ns),
        "items_no_extra_search": sum(1 for x in ns if x == 0),
        "search_empty_total": sum(m.get("search_empty") or 0 for m in metas),
        "prefetch_error_items": sum(1 for m in metas if m.get("prefetch_error")),
        "retrieved_chars_mean": round(statistics.mean(
            [m.get("retrieved_chars") or 0 for m in metas]), 1),
    }


def rag_fair_numeric(arm: str, runs_root: Path, items: dict) -> dict:
    """补充口径：把检索片段并进「允许数字池」后重算 r_num_traceable。

    官方评分器的 ghost 池 = gold ∪ 材料 ∪ context，**不含检索片段**。RAG 臂照着
    检索到的条款写「5%」「6 个月」会被判无出处数字，这是口径问题不是答题问题。
    这里用评分器同一套归一化（numbers_all）只把检索片段并进允许池，重算一次，
    用于判断 r_num_traceable 的下滑有多少来自口径。
    """
    import score_s1_eval_v2 as sc  # 只读引用，不改评分器

    d = runs_root / f"s1-rag-{arm}"
    if not d.exists():
        return {}
    ratios, ratios_official, cleared = [], [], 0
    for sub in sorted(d.iterdir()):
        if not sub.is_dir():
            continue
        o, t = sub / "output.md", sub / "trajectory.json"
        item = items.get(sub.name)
        if not o.exists() or not item:
            continue
        out = o.read_text("utf-8")
        traj = json.loads(t.read_text("utf-8")) if t.exists() else {}
        ret_text = "\n".join(
            str(h.get("title") or "") + "\n" + str(h.get("snippet") or "")
            for r in (traj.get("retrievals") or []) for h in (r.get("results") or []))
        gold = (item.get("expected") or {}).get("gold_answer") or ""
        material = "\n".join((x.get("text") or "") for x in (item["input"].get("documents") or []))
        context = item["input"].get("context") or ""
        out_nums = set(sc.numbers_all(out))
        if not out_nums:
            continue
        base = set(sc.numbers_all(gold)) | set(sc.numbers_all(material)) | set(sc.numbers_all(context))
        plus = base | set(sc.numbers_all(ret_text))
        bad_base = out_nums - base
        bad_plus = out_nums - plus
        ratios_official.append((len(out_nums) - len(bad_base)) / len(out_nums))
        ratios.append((len(out_nums) - len(bad_plus)) / len(out_nums))
        if bad_base and not bad_plus:
            cleared += 1
    if not ratios:
        return {}
    return {
        "n": len(ratios),
        "r_num_traceable_plus_retrieval": round(statistics.mean(ratios), 3),
        "r_num_traceable_official_recompute": round(statistics.mean(ratios_official), 3),
        "items_rescued_by_retrieval": cleared,
        "note": "官方 r_num_traceable 的允许池不含检索片段；本行只把检索片段并入允许池，"
                "其余归一化与评分器一致（numbers_all）",
    }


def load_summary(prefix: str) -> dict | None:
    p = DIR / f"{prefix}-summary.json"
    if not p.exists():
        return None
    return json.loads(p.read_text("utf-8"))


def pick(summary: dict | None, *keys, default=None):
    cur = summary
    for k in keys:
        if not isinstance(cur, dict) or k not in cur:
            return default
        cur = cur[k]
    return cur


def pct(v) -> str:
    return "—" if v is None else f"{v * 100:.1f}%"


def num(v, nd: int = 3) -> str:
    if v is None:
        return "—"
    if isinstance(v, float):
        return f"{v:.{nd}f}"
    return str(v)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs-root", default=str(DIR / "runs"))
    ap.add_argument("--out", default=str(DIR / "rag-l2-results.json"))
    ap.add_argument("--arms", default=",".join(ARMS))
    args = ap.parse_args()
    runs_root = Path(args.runs_root)
    if not runs_root.is_absolute():
        runs_root = DIR / runs_root
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]

    l1 = None
    l1p = DIR / "l1-bench-results.json"
    if l1p.exists():
        l1 = json.loads(l1p.read_text("utf-8"))

    itemset = {}
    ip = DIR / "s1-eval-set-v1.jsonl"
    if ip.exists():
        for line in ip.read_text("utf-8").splitlines():
            if line.strip():
                it = json.loads(line)
                itemset[it["id"]] = it

    results = {"meta": {
        "generated_at": __import__("time").strftime("%Y-%m-%dT%H:%M:%S%z"),
        "arms": arms,
        "runs_root": str(runs_root),
        "faithfulness": {
            "unit": "原子断言（。；！？换行 切分，去标点后 ≥8 字）",
            "pool": "trajectory.retrievals[*].results[*].title+snippet",
            "measure": "字 bigram 覆盖率",
            "threshold": EVIDENCE_COVER,
            "note": "核实性断言（含 建议/核实/咨询/为准/请向）按设计不在检索片段里，"
                    "同步报剔除后的敏感性口径",
        },
        "scorer": "score_s1_eval_v2.py 原样运行（评分口径未改）",
    }, "arms": {}, "reference": {}, "caveats": [
        "R4 引用白名单（score_s1_eval_v2）仍是 材料∪context∪query∪required_citations，"
        "不含检索片段；RAG 臂引用检索到的其它法规标题会被记 ghost citation，"
        "故 r_citation_precision 对三臂系统性偏低，只有三臂横向可比，不能与无检索基线直接比。",
        "lint 的溯源基准在本 runner 里扩到「材料∪context∪检索片段」，与 run_s1_eval.py 的"
        "「材料∪context」不同（否则检索到的条款数字会被判材料外）；这不影响 score_s1_eval_v2 的打分。",
        "claim faithfulness 用的是字符二元覆盖率这一确定性近似，同义改写/箭头式归纳会判不支撑，"
        "绝对值偏保守，只用于三臂横向对照。",
        "评分器的 r_num_traceable / forbidden 数字 ghost 池 = gold∪材料∪context，不含检索片段："
        "RAG 臂照检索到的条款写「5%」「6 个月」会被判无出处数字，这是口径差不是答题差。"
        "故另报一列「r_num_traceable（并入检索片段池）」，用评分器同一套 numbers_all 归一化重算。",
    ]}

    base = load_summary("agent-score-s1-v2")
    if base:
        results["reference"]["s1-v1（无检索基线）"] = {
            "r_fact_mean": pick(base, "all", "r_fact_mean"),
            "r_fact_n": pick(base, "all", "r_fact_n"),
            "r_citation_mean": pick(base, "all", "r_citation_mean"),
            "r_citation_n": pick(base, "all", "r_citation_n"),
            "r_citation_precision_mean": pick(base, "all", "r_citation_precision_mean"),
            "r_forbidden_total": pick(base, "all", "forbidden", "r_forbidden_total"),
            "r_forbidden_items": pick(base, "all", "forbidden", "r_forbidden_items"),
            "forbidden_claim_compliance_rate": pick(base, "all", "forbidden",
                                                    "claim_compliance_rate"),
            "r_num_traceable_mean": pick(base, "all", "r_num_traceable_mean"),
            "refusal": pick(base, "all", "refusal"),
            "empty_outputs": pick(base, "all", "empty_outputs"),
            "steps_mean": pick(base, "all", "steps_mean"),
            "steps_p95": pick(base, "all", "steps_p95"),
            "elapsed_mean": pick(base, "all", "elapsed_mean"),
            "elapsed_p95": pick(base, "all", "elapsed_p95"),
            "run_class_dist": pick(base, "all", "run_class_dist"),
        }

    for arm in arms:
        s = load_summary(f"agent-score-s1-rag-{arm}")
        got = score_arm(arm, runs_root)
        faith = aggregate_faithfulness(got["items"]) if got["items"] else {}
        fair = rag_fair_numeric(arm, runs_root, itemset) if itemset else {}
        row = {
            "r_num_traceable_plus_retrieval": fair.get("r_num_traceable_plus_retrieval"),
            "r_num_traceable_official_recompute": fair.get("r_num_traceable_official_recompute"),
            "items_rescued_by_retrieval": fair.get("items_rescued_by_retrieval"),
            "scored": pick(s, "n_scored"),
            "missing": pick(s, "n_missing"),
            "r_fact_mean": pick(s, "all", "r_fact_mean"),
            "r_fact_n": pick(s, "all", "r_fact_n"),
            "r_fact_item_mean": pick(s, "all", "r_fact_item_mean"),
            "r_citation_mean": pick(s, "all", "r_citation_mean"),
            "r_citation_n": pick(s, "all", "r_citation_n"),
            "r_citation_precision_mean": pick(s, "all", "r_citation_precision_mean"),
            "r_citation_precision_n": pick(s, "all", "r_citation_precision_n"),
            "ghost_citation_items": pick(s, "all", "ghost_citation_items"),
            "r_forbidden_total": pick(s, "all", "forbidden", "r_forbidden_total"),
            "r_forbidden_items": pick(s, "all", "forbidden", "r_forbidden_items"),
            "r_forbidden_exempted": pick(s, "all", "forbidden", "r_forbidden_exempted"),
            "forbidden_counts": pick(s, "all", "forbidden", "counts"),
            "forbidden_claim_compliance_rate": pick(s, "all", "forbidden",
                                                    "claim_compliance_rate"),
            "r_num_traceable_mean": pick(s, "all", "r_num_traceable_mean"),
            "untraceable_items": pick(s, "all", "untraceable_items"),
            "refusal": pick(s, "all", "refusal"),
            "empty_outputs": pick(s, "all", "empty_outputs"),
            "empty_ids": pick(s, "all", "empty_ids"),
            "steps_mean": pick(s, "all", "steps_mean"),
            "steps_p50": pick(s, "all", "steps_p50"),
            "steps_p95": pick(s, "all", "steps_p95"),
            "elapsed_mean": pick(s, "all", "elapsed_mean"),
            "elapsed_p50": pick(s, "all", "elapsed_p50"),
            "elapsed_p95": pick(s, "all", "elapsed_p95"),
            "run_class_dist": pick(s, "all", "run_class_dist"),
            "out_chars_mean": pick(s, "all", "out_chars_mean"),
            "retrieval": retrieval_stats(got["metas"]),
            "claim_faithfulness": faith,
        }
        if l1:
            o = pick(l1, "arms", arm, "orig") or {}
            p = pick(l1, "arms", arm, "para") or {}
            row["l1"] = {
                "hit3_orig": o.get("hit3"), "reg_recall3_orig": o.get("reg_pair_recall3"),
                "hit3_para": p.get("hit3"), "reg_recall3_para": p.get("reg_pair_recall3"),
            }
        results["arms"][arm] = row

    # 法规召回垫底标注
    l1o = {a: (results["arms"][a].get("l1") or {}).get("reg_recall3_orig") for a in arms}
    vals = {a: v for a, v in l1o.items() if v is not None}
    if len(vals) >= 2:
        worst = min(vals, key=vals.get)
        best = max(vals, key=vals.get)
        if vals[best] - vals[worst] >= 0.2:
            results["caveats"].append(
                f"L1 法规 grade2 召回率垫底：{worst} = {pct(vals[worst])}"
                f"（最高 {best} = {pct(vals[best])}，差 {pct(vals[best] - vals[worst])}）。"
                f"{worst} 臂的 L2 结果按任务要求照常跑完并保留，但其答案的条款依据"
                "来源在 L1 就已缺失，L2 指标需与 L1 召回率一起读。")
            results["meta"]["l1_reg_recall_flagged"] = worst

    out = Path(args.out)
    out.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")

    # ---------------- markdown 表 ----------------
    cols = arms + (["s1-v1（无检索基线）"] if base else [])
    ref = results["reference"].get("s1-v1（无检索基线）", {})

    def cell(arm: str, fn) -> str:
        return fn(results["arms"][arm]) if arm in results["arms"] else fn(ref)

    rows = [
        ("L1 法规 grade2 召回@3（原 query，29 个 reg pair 口径）",
         lambda r: pct((r.get("l1") or {}).get("reg_recall3_orig")) if "l1" in r else "—"),
        ("L1 hit@3（原 query）", lambda r: pct((r.get("l1") or {}).get("hit3_orig")) if "l1" in r else "—"),
        ("L1 hit@3（改写 query）", lambda r: pct((r.get("l1") or {}).get("hit3_para")) if "l1" in r else "—"),
        ("r_fact（mean / n）",
         lambda r: f"{num(r.get('r_fact_mean'))} / {r.get('r_fact_n') or '—'}"),
        ("r_citation（mean / n）",
         lambda r: f"{num(r.get('r_citation_mean'))} / {r.get('r_citation_n') or '—'}"),
        ("r_citation_precision（mean / n）",
         lambda r: f"{num(r.get('r_citation_precision_mean'))} / {r.get('r_citation_precision_n') or '—'}"),
        ("r_forbidden 违规数（claims / items）",
         lambda r: f"{num(r.get('r_forbidden_total'))} / {num(r.get('r_forbidden_items'))}"),
        ("forbidden claim 合规率", lambda r: pct(r.get("forbidden_claim_compliance_rate"))),
        ("r_num_traceable（mean）", lambda r: num(r.get("r_num_traceable_mean"))),
        ("r_num_traceable（并入检索片段池，补充口径）",
         lambda r: num(r.get("r_num_traceable_plus_retrieval")) if r.get("r_num_traceable_plus_retrieval") is not None else "—"),
        ("拒答率（3 条不可回答）",
         lambda r: pct((r.get("refusal") or {}).get("unanswerable_rate"))),
        ("误拒答条数", lambda r: num((r.get("refusal") or {}).get("false_refusal_n"))),
        ("空输出", lambda r: num(r.get("empty_outputs"))),
        ("步数 mean / p95", lambda r: f"{num(r.get('steps_mean'), 2)} / {num(r.get('steps_p95'), 1)}"),
        ("耗时 s mean / p95", lambda r: f"{num(r.get('elapsed_mean'), 2)} / {num(r.get('elapsed_p95'), 2)}"),
        ("run_class 分布", lambda r: json.dumps(r.get("run_class_dist") or {}, ensure_ascii=False)),
        ("claim faithfulness micro（supported/total）",
         lambda r: (f"{pct((r.get('claim_faithfulness') or {}).get('ratio_micro'))}"
                    f"（{(r.get('claim_faithfulness') or {}).get('supported_total')}"
                    f"/{(r.get('claim_faithfulness') or {}).get('claims_total')}）")
         if r.get("claim_faithfulness") else "—"),
        ("claim faithfulness item-mean",
         lambda r: pct((r.get("claim_faithfulness") or {}).get("ratio_item_mean"))),
        ("claim faithfulness 剔核实句 micro",
         lambda r: pct(((r.get("claim_faithfulness") or {}).get("non_hedge") or {}).get("ratio_micro"))),
        ("检索：prefetch 条数均值 / 空检索条",
         lambda r: (f"{num((r.get('retrieval') or {}).get('prefetch_n_mean'), 2)} / "
                    f"{num((r.get('retrieval') or {}).get('prefetch_empty_items'))}")
         if r.get("retrieval") else "—"),
        ("检索：主动补查次数均值（总）",
         lambda r: (f"{num((r.get('retrieval') or {}).get('n_search_mean'), 2)}"
                    f"（{num((r.get('retrieval') or {}).get('n_search_total'))}）")
         if r.get("retrieval") else "—"),
    ]
    md = ["# RAG 三臂 L2 端到端对照（53 条 S1 问答，同一 v4 回路、同一提示词）", ""]
    md.append("| 指标 | " + " | ".join(cols) + " |")
    md.append("|" + "---|" * (len(cols) + 1))
    for name, fn in rows:
        md.append(f"| {name} | " + " | ".join(cell(a, fn) for a in cols) + " |")
    md.append("")
    md.append("口径与注意：")
    for c in results["caveats"]:
        md.append(f"- {c}")
    md_text = "\n".join(md)
    mdp = out.with_name(out.stem + ".md")
    mdp.write_text(md_text, encoding="utf-8")
    print(md_text)
    print(f"\nwrote {out}\nwrote {mdp}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
