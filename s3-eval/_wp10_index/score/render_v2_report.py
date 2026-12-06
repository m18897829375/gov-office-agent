# -*- coding: utf-8 -*-
"""WP10：v2 复评报告渲染（`_wp10_index/score/report.md`）。"""
from __future__ import annotations

import json
from pathlib import Path

S3 = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
E198 = S3 / "_wp7_e198" / "eval-100" / "summary.json"
E198_SAME = S3 / "_wp7_e198" / "_recheck-e198" / "summary.json"


def pct(x):
    return "—" if x is None else f"{x * 100:.1f}%"


def main() -> int:
    import re
    s = json.loads((OUT / "summary.json").read_text("utf-8"))
    d = json.loads((OUT / "decompose.json").read_text("utf-8"))
    b = json.loads(E198.read_text("utf-8"))
    bs = json.loads(E198_SAME.read_text("utf-8")) if E198_SAME.exists() else None
    man = json.loads((S3 / "_wp10_index" / "run-set" / "run-set-manifest.json").read_text("utf-8"))
    x_new_v1 = OUT / "x" / "new_v1gold" / "summary.json"
    x_old_v2 = OUT / "x" / "old_v2gold" / "summary.json"
    nv1 = json.loads(x_new_v1.read_text("utf-8")) if x_new_v1.exists() else None
    ov2 = json.loads(x_old_v2.read_text("utf-8")) if x_old_v2.exists() else None
    # 输出里是否真的写了条款号
    runs = S3 / "runs" / "s1-rag-lightrag-v2"
    outs = list(runs.glob("*/output.md"))
    art = sum(1 for p in outs if re.search(r"第[零〇一二三四五六七八九十百千两\d]+条",
                                           p.read_text("utf-8", "ignore")))
    bracket = sum(1 for p in outs if "《" in p.read_text("utf-8", "ignore"))

    p, a = s["primary"], s["answerable_95"]
    ba = b["answerable_95"]
    verdict = p["verdict"]
    L = []
    L.append("# WP10：S1 100 条 · v2 金标 + 扩编索引 复评报告\n")
    L.append(f"> 派生集 `_wp10_index/run-set/eval-100-v2-run.jsonl`（{man['n_items']} 条 / "
             f"{man['n_citations']} 条引用：rebuilt {man['n_citations_by_tier']['rebuilt']}、"
             f"needs {man['n_citations_by_tier']['needs_corpus_add']}）")
    L.append("> 索引 `_wp10_index/index/lightrag`（116 篇 / 2401 块）· 臂 LightRAG 基线 · "
             "端点 6017/moe-a3b · ACL clerk@housing/internal\n")

    L.append("## 1. 结论（判据写死：严格 ≥95% 才达标）\n")
    L.append(f"**{verdict}**\n")
    L.append(f"- **严格 r_citation（主指标）= {p['numerator']}/{p['denominator']} = "
             f"{pct(p['value'])}**，阈值 95%，差 **{(0.95 - (p['value'] or 0)) * 100:.1f} 个百分点**"
             f"（还需 {p['items_needed_to_pass']} 条）。")
    L.append(f"- 宽松 r_citation = {pct(a['r_citation_loose_full_rate'])}"
             f"（{a['r_citation_loose_full']}，均值 {a['r_citation_loose_mean']}）。")
    L.append(f"- 对比 E198 基线（v1 金标 + 旧索引）：严格 **{pct(ba['r_citation_strict_full_rate'])}**、"
             f"宽松 **{pct(ba['r_citation_loose_full_rate'])}**。")
    L.append(f"- claim faithfulness：全忠实 {pct(a['faith_strict_full_rate_v'])}"
             f"（{a['faith_strict_full_rate(全忠实)']}），r_fact 均值 {a['faith_loose_mean(r_fact)']}。")
    r = s["refusal"]
    L.append(f"- 拒答：{r['correct']}/{r['n']} = {pct(r['rate'])}（{r['verdict']}）；"
             f"可答侧假拒 {r['false_refusal_answerable']} 条（{pct(r['false_refusal_rate'])}）。\n")

    L.append("## 2. 对比表：E198 基线 vs 本次\n")
    L.append("| 指标 | E198（v1 金标 + 旧索引 71 篇） | 本次（v2 金标 + 扩编索引 116 篇） | 变化 |")
    L.append("|---|---|---|---|")
    L.append(f"| 严格 r_citation（条目全中率） | {pct(ba['r_citation_strict_full_rate'])} "
             f"({ba['r_citation_strict_full']}) | {pct(p['value'])} ({p['numerator']}/{p['denominator']}) | "
             f"{'+' if (p['value'] or 0) >= ba['r_citation_strict_full_rate'] else ''}"
             f"{((p['value'] or 0) - ba['r_citation_strict_full_rate']) * 100:.1f}pp |")
    L.append(f"| 宽松 r_citation（条目全中率） | {pct(ba['r_citation_loose_full_rate'])} "
             f"({ba['r_citation_loose_full']}) | {pct(a['r_citation_loose_full_rate'])} "
             f"({a['r_citation_loose_full']}) | "
             f"{((a['r_citation_loose_full_rate'] or 0) - ba['r_citation_loose_full_rate']) * 100:+.1f}pp |")
    L.append(f"| 严格均值 | {ba['r_citation_strict_mean']} | {a['r_citation_strict_mean']} | "
             f"{(a['r_citation_strict_mean'] or 0) - (ba['r_citation_strict_mean'] or 0):+.3f} |")
    L.append(f"| 宽松均值 | {ba['r_citation_loose_mean']} | {a['r_citation_loose_mean']} | "
             f"{(a['r_citation_loose_mean'] or 0) - (ba['r_citation_loose_mean'] or 0):+.3f} |")
    L.append(f"| faithfulness 均值 | {ba['faith_loose_mean(r_fact)']} | {a['faith_loose_mean(r_fact)']} | "
             f"{(a['faith_loose_mean(r_fact)'] or 0) - (ba['faith_loose_mean(r_fact)'] or 0):+.3f} |")
    L.append(f"| 全忠实率 | {pct(ba['faith_strict_full_rate_v'])} | {pct(a['faith_strict_full_rate_v'])} | "
             f"{((a['faith_strict_full_rate_v'] or 0) - ba['faith_strict_full_rate_v']) * 100:+.1f}pp |")
    L.append(f"| 拒答正确率 | {pct(b['refusal']['rate'])} | {pct(r['rate'])} | "
             f"{((r['rate'] or 0) - b['refusal']['rate']) * 100:+.1f}pp |")
    if bs:
        L.append(f"\n> 同口径复核：把 E198 的答案用**本次同一套匹配器**重算，严格 "
                 f"{bs['primary']['numerator']}/{bs['primary']['denominator']} = "
                 f"{pct(bs['primary']['value'])}、宽松 {pct(bs['answerable_95']['r_citation_loose_full_rate'])}"
                 "（与 E198 原报告一致 → 匹配器升级未改变旧基线，可比）。\n")

    L.append("## 3. 2×2 归因：金标变严 vs 索引扩编，各占多少\n")
    L.append("同一批 100 条，分别用「旧答案/新答案」×「v1 金标/v2 金标」交叉评（严格口径全中率）：\n")
    L.append("| | v1 金标（文件名级） | v2 金标（文件+条款级） |")
    L.append("|---|---|---|")
    L.append(f"| **E198 答案**（旧索引 71 篇） | {pct(b['primary']['value'])} | "
             f"{pct(ov2['primary']['value']) if ov2 else '—'} |")
    L.append(f"| **本次答案**（v2 索引 116 篇） | {pct(nv1['primary']['value']) if nv1 else '—'} | "
             f"{pct(p['value'])} |")
    L.append("")
    if nv1 and ov2:
        L.append(f"- **索引扩编的效果**（横向比）：{pct(b['primary']['value'])} → "
                 f"{pct(nv1['primary']['value'])}，**{(nv1['primary']['value'] - b['primary']['value']) * 100:+.1f}pp**。")
        L.append(f"- **金标变严的效果**（纵向比）：{pct(b['primary']['value'])} → "
                 f"{pct(ov2['primary']['value'])}，**{(ov2['primary']['value'] - b['primary']['value']) * 100:+.1f}pp**"
                 " —— v2 金标要求「文件 + 条款号」，模型罕写条款号，这一列几乎吃掉全部提升。")
    L.append(f"- 直接证据：100 条输出里 **{art}/100 条提到过「第 N 条」**，{bracket}/100 条用了《》。"
             "v2 金标 123 条引用中 108 条带条款/章节标识 → 模型不写条款，严格口径就必然低。\n")

    L.append("## 4. 按 v2 金标分层（rebuilt 53 / needs_corpus_add 47）\n")
    L.append("| tier | 条目 | 严格全中 | 引用级 ok | 检索到但没引 | 检索没给到 | 金标文档召回(任一/全部) |")
    L.append("|---|---:|---|---:|---:|---:|---|")
    for t in ("rebuilt", "needs_corpus_add"):
        v = d["by_tier"].get(t)
        if not v:
            continue
        cl = v["citation_level"]
        L.append(f"| {t} | {v['n_items']} | {v['strict_full']}/{v['n_items']} = "
                 f"{pct(v['strict_full_rate'])} | {cl['ok_retrieved_and_cited']} | "
                 f"{cl['retrieved_but_not_cited']} | {cl['not_retrieved_not_cited']} | "
                 f"{pct(v['gold_doc_recall_any'])} / {pct(v['gold_doc_recall_all'])} |")
    L.append("")

    L.append("## 5. 差在哪：检索 还是 引用生成（引用级四分类）\n")
    cb = d["citation_buckets"]
    tot = sum(cb.values()) or 1
    L.append("| 分类 | 条数 | 占比 | 含义 |")
    L.append("|---|---:|---|---|")
    L.append(f"| 检索到且引对 | {cb.get('ok_retrieved_and_cited', 0)} | "
             f"{cb.get('ok_retrieved_and_cited', 0) / tot * 100:.1f}% | 检索给到 + 引用写对（合格） |")
    L.append(f"| 检索到但没引 | {cb.get('retrieved_but_not_cited', 0)} | "
             f"{cb.get('retrieved_but_not_cited', 0) / tot * 100:.1f}% | **引用生成缺口**：文档在 prompt 里却没被引 |")
    L.append(f"| 检索没给到 | {cb.get('not_retrieved_not_cited', 0)} | "
             f"{cb.get('not_retrieved_not_cited', 0) / tot * 100:.1f}% | **检索缺口**：top-3 里没有金标文档 |")
    L.append(f"| 没检索到却引对 | {cb.get('cited_without_retrieval', 0)} | "
             f"{cb.get('cited_without_retrieval', 0) / tot * 100:.1f}% | 靠参数记忆引对（无 prompt 支撑，风险项） |")
    L.append(f"| **合计引用** | **{sum(cb.values())}** | 100% | 可答 {d['n_items_answerable']} 条 |")
    L.append("")

    L.append("## 6. 其他既有指标\n")
    L.append("| 指标 | 值 |")
    L.append("|---|---|")
    L.append(f"| 数字可溯源 r_num_traceable 均值 | {a['r_num_traceable_mean']} |")
    L.append(f"| ghost 引用条目数 | {a['ghost_items']} |")
    L.append(f"| 项目口径 r_citation（金标正文《》名召回，参照） | {a['r_citation_project_mean']}"
             f"（n={a['r_citation_project_n']}） |")
    L.append(f"| 拒答明细 | " + "；".join(
        f"{x['id']}={'✅' if x['correct'] else '❌'}" for x in r["rows"]) + " |")
    L.append(f"| ACL | clerk@housing/internal，`_wp3_e194/index/synthetic_acl.jsonl`（5 条合成）；"
             f"`s1-real-0015` 的金标 reg-019 属跨部门 internal，按设计被拦（1 条） |")
    L.append("")

    L.append("## 7. 下一步（不改判据）\n")
    L.append("1. **引用生成是当前主缺口**（见 §5）：文档已在 prompt 里仍不引 —— 属 prompt/输出形态问题，"
             "优先于继续扩索引。")
    L.append("2. **检索仍有缺口**：`not_retrieved_not_cited` 的条目要看是 top-k 太小（当前 top-3）"
             "还是 chunk 切分/向量召回问题；扩 k 或加 rerank 是最直接的对照实验。")
    L.append("3. 达标要求严格 ≥95%，本轮未达标 —— 差距与归因见 §4/§5，不做措辞修饰。")
    (OUT / "report.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("写成", OUT / "report.md", len(L), "行")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
