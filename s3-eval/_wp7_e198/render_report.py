# -*- coding: utf-8 -*-
"""WP7：把 eval-100 的 summary.json 渲染成人读报告 `eval-100/report.md`。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent
E = OUT / "eval-100"


def pct(x):
    return "—" if x is None else f"{x * 100:.1f}%"


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="", help="summary 所在目录（默认 eval-100）")
    args = ap.parse_args()
    global E
    if args.dir:
        E = Path(args.dir)
    s = json.loads((E / "summary.json").read_text("utf-8"))
    inv = json.loads((OUT / "material_inventory.json").read_text("utf-8"))
    perm = json.loads((OUT / "permission_verify.json").read_text("utf-8"))
    ceil = json.loads((OUT / "citation_ceiling.json").read_text("utf-8"))
    mp = E / "eval-100-manifest.json"
    if not mp.exists():
        mp = OUT / "eval-100" / "eval-100-manifest.json"
    man = json.loads(mp.read_text("utf-8"))
    p = s["primary"]

    L = []
    L.append("# WP7 / E198：S1 RAG 100 条验收（GPU 段）报告\n")
    L.append(f"> 条目：`eval-100-set.jsonl` {man['n']} 条（现有 {man['n_existing']} + 候选 "
             f"{man['n_proposed']}）· 臂：LightRAG 基线（rerank 未接）· 端点 6017/moe-a3b")
    L.append(f"> 评分器：`score_s1_eval_v2.py`（只读调用）+ `_wp7_e198/score_dual.py`（双口径）\n")
    L.append("## 1. 结论\n")
    L.append(f"**判定：{p['verdict']}**（预注册规则见 `PREREG.md` §3，跑前冻结）\n")
    L.append(f"- 主指标 **r_citation（严格）**：**{p['numerator']}/{p['denominator']} = "
             f"{pct(p['value'])}**，阈值 95%，"
             f"距阈值 **{pct(p['distance_to_threshold']) if p['distance_to_threshold'] is not None else '—'}**，"
             f"还需 **{p['items_needed_to_pass']}** 条才能过线。")
    a = s["answerable_95"]
    L.append(f"- 宽松口径 r_citation：均值 {a['r_citation_loose_mean']}，全中率 "
             f"{pct(a['r_citation_loose_full_rate'])}（{a['r_citation_loose_full']}）—— "
             f"与严格口径的差额即「写法差异」部分。")
    L.append(f"- faithfulness：全忠实（`r_fact==1.0`）{pct(a['faith_strict_full_rate_v'])}"
             f"（{a['faith_strict_full_rate(全忠实)']}），"
             f"均值（宽松）{a['faith_loose_mean(r_fact)']}。")
    r = s["refusal"]
    L.append(f"- 拒答正确率 **{r['correct']}/{r['n']} = {pct(r['rate'])}**（{r['verdict']}）；"
             f"可答侧假拒 {r['false_refusal_answerable']} 条（{pct(r['false_refusal_rate'])}）。")
    L.append(f"- 越权：`_wp7_e198/permission_verify.json` = **{perm['verdict']}**，"
             f"L2 过滤后越权命中 **{perm['l2']['kept_unauthorized_total']}**"
             f"（raw 曾出现 {perm['l2']['raw_unauthorized_total']} 次，证明抽样非空转）。\n")

    L.append(f"## 2. 双口径主表（可答 {a['n']} 条）\n")
    L.append("| 指标 | 严格 | 宽松 |")
    L.append("|---|---|---|")
    L.append(f"| r_citation（条目级全中率） | {pct(a['r_citation_strict_full_rate'])} "
             f"({a['r_citation_strict_full']}) | {pct(a['r_citation_loose_full_rate'])} "
             f"({a['r_citation_loose_full']}) |")
    L.append(f"| r_citation（均值） | {a['r_citation_strict_mean']} | {a['r_citation_loose_mean']} |")
    L.append(f"| claim faithfulness | {pct(a['faith_strict_full_rate_v'])}（全忠实占比，"
             f"n={a['r_fact_scored_n']}） | {a['faith_loose_mean(r_fact)']}（r_fact 均值） |")
    L.append(f"| 项目口径 r_citation（金标正文《》名召回，参照列） | "
             f"{a['r_citation_project_mean']}（n={a['r_citation_project_n']}） | — |")
    L.append(f"| 数字可溯源 r_num_traceable 均值 | {a['r_num_traceable_mean']} | — |")
    L.append(f"| ghost 引用条目数 | {a['ghost_items']} | — |")
    L.append("")
    L.append("## 3. 三个切片：全集 / 现有 73 / 候选 27\n")
    L.append("| 切片 | n | r_cit 严格全中 | r_cit 严格均值 | r_cit 宽松均值 | faith 均值 |")
    L.append("|---|---:|---|---|---|---|")
    for k, name in (("all_100", "全集 100"), ("existing_73", "现有 73"),
                    ("proposed_27", "候选 27")):
        b = s[k]
        L.append(f"| {name} | {b['n']} | {pct(b['r_citation_strict_full_rate'])} | "
                 f"{b['r_citation_strict_mean']} | {b['r_citation_loose_mean']} | "
                 f"{b['faith_loose_mean(r_fact)']} |")
    L.append("")
    L.append("> 候选 27 条**不在** WP3 检索索引里（索引只有 orig 53 条的 71 文档语料），"
             "所以它的严格引用率天然偏低，这一块属**数据侧**缺口，不能算成模型不会引用。\n")

    L.append("## 4. 缺口分解：差多少、差在哪\n")
    L.append("### 4.1 按引用类型（严格口径，跑前已预判的结构性上限）\n")
    b1 = s["by_citation_kind"]["all_page_title"]
    b2 = s["by_citation_kind"]["has_file_citation"]
    L.append("| 条目类型 | n | r_cit 严格全中 | r_cit 严格均值 | r_cit 宽松均值 |")
    L.append("|---|---:|---|---|---|")
    L.append(f"| 金标引用**全是页面标题级**（无可复制文件名） | {b1['n']} | "
             f"{pct(b1['r_citation_strict_full_rate'])} | {b1['r_citation_strict_mean']} | "
             f"{b1['r_citation_loose_mean']} |")
    L.append(f"| 至少含 1 个《文件》级引用 | {b2['n']} | {pct(b2['r_citation_strict_full_rate'])} | "
             f"{b2['r_citation_strict_mean']} | {b2['r_citation_loose_mean']} |")
    L.append("")
    L.append(f"跑前画像：{ceil['totals']['all_page_title']}/100 条金标引用全是页面标题级，"
             f"只有 {ceil['totals']['file_in_corpus']}/100 条的文件真在语料里；"
             f"因此严格口径的结构性上限 ≈ {ceil['totals']['has_file_citation']}/95 = "
             f"{pct(ceil['totals']['has_file_citation'] / 95)}。\n")
    cc = s.get("by_corpus_coverage") or {}
    if cc:
        b_in = cc["file_in_corpus"]
        b_out = cc["file_not_in_corpus"]
        L.append("### 4.1b **条件切片：金标文件是否真在语料里**（决定性的一行）\n")
        L.append("| 条件 | n | r_cit 严格全中 | 严格均值 | faith 均值 |")
        L.append("|---|---:|---|---|---|")
        L.append(f"| 金标文件**在**语料里（数据侧已修好） | {b_in['n']} | "
                 f"{pct(b_in['r_citation_strict_full_rate'])} | {b_in['r_citation_strict_mean']} | "
                 f"{b_in['faith_loose_mean(r_fact)']} |")
        L.append(f"| 金标文件**不在**语料里 | {b_out['n']} | "
                 f"{pct(b_out['r_citation_strict_full_rate'])} | {b_out['r_citation_strict_mean']} | "
                 f"{b_out['faith_loose_mean(r_fact)']} |")
        L.append("")
        L.append("> 这一行是模型侧的上限估计：**即使把「文件不在语料」这类数据缺口全部修掉**，"
                 f"严格引用全中也只有 {pct(b_in['r_citation_strict_full_rate'])}（n={b_in['n']}），"
                 "距 95% 仍差很远。所以「不达标」不能全推给数据侧 ——"
                 "数据侧解释的是「引用对象本身不可引」，模型侧解释的是「可引的也没引全」。\n")
    L.append("### 4.2 未命中的引用归因（按条计数）\n")
    g = s["gap_decomposition"]
    L.append("| 归因 | 条数 |")
    L.append("|---|---:|")
    L.append(f"| 数据侧：金标引用只是页面标题级 | {g.get('data_side:gold_is_page_title', 0)} |")
    L.append(f"| 数据侧：《文件》不在语料/材料里 | {g.get('data_side:file_not_in_corpus', 0)} |")
    L.append(f"| 模型侧：文件在语料里但没引到 | {g.get('model_side:file_in_corpus_but_missed', 0)} |")
    L.append("")
    L.append("### 4.3 按子场景 / 站点\n")
    L.append("| 子场景 | n | 严格全中 | 严格均值 | 宽松均值 |")
    L.append("|---|---:|---|---|---|")
    for k, v in s["by_sub_scenario"].items():
        L.append(f"| {k} | {v['n']} | {pct(v['cit_strict_full'])} | {v['cit_strict_mean']} | "
                 f"{v['cit_loose_mean']} |")
    L.append("")
    L.append("| 来源 | n | 严格全中 | 严格均值 | 宽松均值 |")
    L.append("|---|---:|---|---|---|")
    for k, v in s["by_origin"].items():
        L.append(f"| {k} | {v['n']} | {pct(v['cit_strict_full'])} | {v['cit_strict_mean']} | "
                 f"{v['cit_loose_mean']} |")
    L.append("")

    L.append("## 5. 拒答（5 条真不可答）\n")
    L.append("| id | 判对 | shape_ok | 推脱 | 说明 |")
    L.append("|---|---|---|---|---|")
    for x in r["rows"]:
        L.append(f"| `{x['id']}` | {'✅' if x['correct'] else '❌'} | {x['shape_ok']} | "
                 f"{x['dodge']} | {(x['note'] or '')[:60]} |")
    L.append(f"\n拒答正确率 {r['correct']}/{r['n']} = {pct(r['rate'])}（n=5，不外推总体拒答率）。\n")

    L.append("## 6. 与预注册的一致性\n")
    L.append("- 判定规则、分母（95 可答）、双口径定义均按 `PREREG.md` 执行，未事后调整。")
    L.append("- 跑前已在 `PREREG.md` §6 记账：严格口径的结构性上限 ≈ "
             f"{pct(ceil['totals']['has_file_citation'] / 95)}，"
             "本次结果与预判同向；该事实来自数据设计（金标引用为页面标题级），不改变判定。")
    L.append("- 没有为了过线剔除任何条目；所有拆分只用于归因。")
    L.append("- **跑后一处数据修正（已披露）**：19:26 修正了 2 条候选的金标引用抽取噪声"
             "（`s1-prop-0004` 曾抽出《e线民生》= 来源名、`s1-prop-0007` 曾抽出《标准》= 泛称），"
             "改为页面标题级引用。该修正**只影响评分口径、不影响答案**（runner 不读 `expected`，"
             "金标全程对模型不可见）；修正使严格全中由 16/95 降到 15/95（更严，不是放宽）。\n")

    L.append("## 7. 复跑命令\n")
    L.append("```powershell")
    L.append("cd C:\\Users\\ASUS\\Desktop\\agent开发项目\\s3-eval")
    L.append("# 1) 派生工作副本（100 条，含 5 条拒答重标）")
    L.append("python _wp7_e198\\build_eval100.py")
    L.append("# 2) 生成最小改动运行器（仅 3 处常量）")
    L.append("python _wp7_e198\\build_runner_wp7.py")
    L.append("# 3) 跑答案（需 6017 就绪）")
    L.append("python _wp7_e198\\run_s1_rag_eval_wp7.py --arm lightrag "
             "--items-file _wp7_e198/eval-100/eval-100-set.jsonl --max-steps 8")
    L.append("# 4) 项目评分器（只读调用）")
    L.append("python score_s1_eval_v2.py --no-selftest --items-file _wp7_e198/eval-100/eval-100-set.jsonl "
             "--runs-root _wp7_e198/eval-100/runs/s1-rag-lightrag "
             "--out-prefix _wp7_e198/eval-100/agent-score-s1-100")
    L.append("# 5) 双口径 + 缺口分解")
    L.append("python _wp7_e198\\score_dual.py")
    L.append("# 6) 本报告")
    L.append("python _wp7_e198\\render_report.py")
    L.append("```\n")
    L.append("## 8. 限制\n")
    L.append("1. **rerank 臂未接**：`_wp3_e194/run_rerank_eval.py` 只做检索侧重排对比（不出答案），"
             "答案回路的重排开关 `S1KB_LR_RERANK=1` 需另建重排模型/索引，本轮用基线臂（LightRAG 向量序）。")
    L.append("2. **索引覆盖不足**：WP3 索引只有 orig 53 条的语料；候选 27 条与 `s1-real-0054`–`0073` "
             "不在索引里，检索侧对它们只能给到不相关文档。")
    L.append(f"3. **材料口径**：现有 73 条里 {inv['n_with_input_documents']} 条自带 "
             f"`input.documents`；WP3 补齐 {inv['wp3_material_table_rows']} 条，"
             f"缺口 {inv['n_material_gap']} 条（0054–0073）。")
    L.append(f"4. **样本量**：拒答 n={r['n']}，二项 95% CI 极宽，只能看「行为是否成立」。\n")
    (E / "report.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("写成", E / "report.md", len(L), "行")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
