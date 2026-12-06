# -*- coding: utf-8 -*-
"""把 `_wp3_e194/recall_summary.json` 渲染成 `_wp3_e194/recall.md`。

    python _wp3_e194/render_recall_md.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

S3 = Path(__file__).resolve().parents[1]
OUT = S3 / "_wp3_e194"


def pct(v) -> str:
    return "—" if v is None else f"{v * 100:.1f}%"


def pp(v, nd=1) -> str:
    return "—" if v is None else f"{v * 100:+.{nd}f}pp"


def main() -> int:
    d = json.loads((OUT / "recall_summary.json").read_text(encoding="utf-8"))
    meta = d["meta"]
    sets = d["sets"]
    o = sets["orig"]
    p = sets["para"]

    L = []
    A = L.append
    A("# rerank 前后召回对照（LightRAG 臂 × 法规 grade2 召回 / 两套 query 集）")
    A("")
    A(f"> 生成：{meta['generated_at']}　｜　臂：`rag_arms/arm_lightrag.py`"
      f"（`S1KB_LR_RERANK=1`）　｜　重排模型：本地 "
      f"`_cache/rerank-e193/models/bge-reranker-base`")
    A("> 口径：只调 `search_policy` 同一契约；同文档去重关闭；命中 = gold grade2 文档"
      "出现在 top-k；**法规 pair 召回** = 29（原）/ 58（改写）个"
      "(query, 法规文档) pair 中被召回的比例")
    A("")
    A("## 1. 结论先行")
    A("")
    reg_o = o["rerank"]["3"]["reg_pair_recall"]
    reg_p = p["rerank"]["3"]["reg_pair_recall"]
    vec_o = o["vec"]["3"]["reg_pair_recall"]
    vec_p = p["vec"]["3"]["reg_pair_recall"]
    A(f"1. **rerank 没有提升法规 grade2 召回@3，反而小幅下降**：原 query "
      f"{pct(vec_o)} → **{pct(reg_o)}**（{o['vec']['3']['reg_pair_hit']}/"
      f"{o['vec']['3']['reg_pair_n']} → {o['rerank']['3']['reg_pair_hit']}/"
      f"{o['rerank']['3']['reg_pair_n']}），改写 {pct(vec_p)} → **{pct(reg_p)}**"
      f"（{p['vec']['3']['reg_pair_hit']}/{p['vec']['3']['reg_pair_n']} → "
      f"{p['rerank']['3']['reg_pair_hit']}/{p['rerank']['3']['reg_pair_n']}）。"
      "两套都只差 1 个 pair，McNemar 精确检验 p=1.0，**不显著**——"
      "结论是「无改善」，不是「显著变差」。")
    A(f"2. **但 rerank 明显改善了「把对的文档排到第 1 位」**：改写集 hit@1 "
      f"{pct(p['vec']['1']['hit'])} → **{pct(p['rerank']['1']['hit'])}**"
      f"（{pp(p['rerank']['1']['hit'] - p['vec']['1']['hit'])}），"
      f"MRR {p['vec']['3']['mrr']:.3f} → **{p['rerank']['3']['mrr']:.3f}**；"
      f"hit@3 {pct(p['vec']['3']['hit'])} → **{pct(p['rerank']['3']['hit'])}**。"
      "即「问答页类命中」更靠前，但**法规条款召回不涨**。")
    A(f"3. **放宽到 top-5 时 rerank 也降**：法规 pair 召回@5 原 "
      f"{pct(o['vec']['5']['reg_pair_recall'])} → {pct(o['rerank']['5']['reg_pair_recall'])}、"
      f"改写 {pct(p['vec']['5']['reg_pair_recall'])} → {pct(p['rerank']['5']['reg_pair_recall'])}。"
      "说明 cross-encoder 会把一部分法规块**压到第 5 位之后**，不是「排序噪声」。")
    A(f"4. **成本**：单条查询 p50 **{meta['elapsed_ms_p50']} ms** / p95 "
      f"**{meta['elapsed_ms_p95']} ms**（原基线 168.9–174.2 ms），"
      "即约 17× 延迟换 hit@1 的 5.7pp。本机 CPU、单模型、小样本。")
    A("5. **定位**：这是**离线半程**的接入验证 + 数字，不是「已验证生产能力」。"
      "结论对 `bge-reranker-base` + 训练域内的 bge-small 向量 + 71 篇小语料成立，"
      "换模型/换语料需重测。")
    A("")
    A("## 2. 基线可复现性（先证明这把尺子没变）")
    A("")
    br = meta["baseline_repro"]
    A(f"- 历史基线来自 `_cache/s1kb/l1cache/l1_lightrag.jsonl`（E1–E4 那次 L1 bench 的"
      f"原始落盘，本轮**只读**）。复算结果：原 query 法规 pair 召回@3 = "
      f"**{pct(o['hist']['3']['reg_pair_recall'])}**"
      f"（{o['hist']['3']['reg_pair_hit']}/{o['hist']['3']['reg_pair_n']}）、"
      f"改写 = **{pct(p['hist']['3']['reg_pair_recall'])}**"
      f"（{p['hist']['3']['reg_pair_hit']}/{p['hist']['3']['reg_pair_n']}），"
      "与 `RAG-BENCH-REPORT.md` 的 **62.1% / 55.2%** 逐位一致。")
    A(f"- 本轮实跑把候选池从 3 放宽到 {meta['rerank_pool']} 后，**向量序 top-3 与历史"
      f" top-3 逐条一致 {br['top3_identical_order']}/{br['compared']}（顺序）/"
      f"{br['top3_identical_set']}/{br['compared']}（集合）**——所以下面「向量序」"
      "一列就是历史基线，不是重算的新基线。")
    A(f"- 检索路径：LightRAG 1.5.8 `aquery_data()`，`mode_effective=naive`"
      f"（图谱 0 节点，降级纯向量），embedding `bge-small-zh-v1.5` 512d，"
      f"查询侧加 bge 检索指令；候选池 20 块。")
    A("")
    A("## 3. 召回表（两套 query 集 × 三档 top-k）")
    A("")
    A("### 3.1 原 query（53 条，L0 金标准原文）")
    A("")
    A("| k | 法规 pair 召回（向量序 / 重排） | 变化 | 法规 pair 命中 | "
      "法规 query 召回（向量 / 重排） | hit@k（向量 / 重排） | MRR（向量 / 重排） |")
    A("|---|---|---|---|---|---|---|")
    for k in ("1", "3", "5"):
        v, r = o["vec"][k], o["rerank"][k]
        A(f"| top-{k} | **{pct(v['reg_pair_recall'])}** / **{pct(r['reg_pair_recall'])}** "
          f"| {pp((r['reg_pair_recall'] or 0) - (v['reg_pair_recall'] or 0))} "
          f"| {v['reg_pair_hit']}/{v['reg_pair_n']} → {r['reg_pair_hit']}/{r['reg_pair_n']} "
          f"| {pct(v['reg_query_recall'])} / {pct(r['reg_query_recall'])} "
          f"| {pct(v['hit'])} / {pct(r['hit'])} "
          f"| {v['mrr']:.3f} / {r['mrr']:.3f} |")
    A("")
    A("### 3.2 改写 query（106 条 = 53 × v1/v2，`s1-rag-queries-paraphrase.jsonl`）")
    A("")
    A("| k | 法规 pair 召回（向量序 / 重排） | 变化 | 法规 pair 命中 | "
      "法规 query 召回（向量 / 重排） | hit@k（向量 / 重排） | MRR（向量 / 重排） |")
    A("|---|---|---|---|---|---|---|")
    for k in ("1", "3", "5"):
        v, r = p["vec"][k], p["rerank"][k]
        A(f"| top-{k} | **{pct(v['reg_pair_recall'])}** / **{pct(r['reg_pair_recall'])}** "
          f"| {pp((r['reg_pair_recall'] or 0) - (v['reg_pair_recall'] or 0))} "
          f"| {v['reg_pair_hit']}/{v['reg_pair_n']} → {r['reg_pair_hit']}/{r['reg_pair_n']} "
          f"| {pct(v['reg_query_recall'])} / {pct(r['reg_query_recall'])} "
          f"| {pct(v['hit'])} / {pct(r['hit'])} "
          f"| {v['mrr']:.3f} / {r['mrr']:.3f} |")
    A("")
    A("> 说明：历史基线的契约封顶 top-3，所以「向量序」在 k=5 两列不是历史产物，"
      "而是本轮把候选池放宽到 20 后同一向量序的前 5 位（k≤3 时与历史逐条一致，见 §2）。"
      "重排列同样是「向量召回 20 个块 → cross-encoder 重排 → 取前 k」。")
    A("")
    A("## 4. 显著性（pair 级配对）")
    A("")
    A("| 集 | k | 命中→未命中 (b) | 未命中→命中 (c) | McNemar 双侧 p | "
      "bootstrap 95% CI（向量序） | bootstrap 95% CI（重排） |")
    A("|---|---|---|---|---|---|---|")
    labels = {"orig": "原 query", "para": "改写"}
    for key, blk in (("orig", o), ("para", p)):
        for k in ("3", "5"):
            s = blk["significance"][f"k{k}"]
            m = s["mcnemar"]
            A(f"| {labels[key]} | {k} | {m['b_pre_hit_post_miss']} | "
              f"{m['c_pre_miss_post_hit']} | {m['p']} | "
              f"{pct(s['bootstrap_vec']['point'])} "
              f"[{pct(s['bootstrap_vec']['ci95'][0])}, {pct(s['bootstrap_vec']['ci95'][1])}] | "
              f"{pct(s['bootstrap_rerank']['point'])} "
              f"[{pct(s['bootstrap_rerank']['ci95'][0])}, {pct(s['bootstrap_rerank']['ci95'][1])}] |")
    A("")
    A("口径：")
    A("- **McNemar 精确检验**在 pair 级展开的 2×2 表上做（二项，p=0.5），"
      "只数 discordant pair（b/c），不受 pair 总数影响。")
    A("- **bootstrap** 对 pair 重采样 2000 次（seed=42），报 95% 百分位区间；"
      "两个区间大面积重叠，与 McNemar 的「不显著」同向。")
    A("- 样本量警告：原 query 只有 29 个 pair、改写 58 个，单个 pair = "
      "3.4pp / 1.7pp，任何 <2 个 pair 的变化都在噪声内。")
    A("")
    A("## 5. 逐条 top-3 变化明细")
    A("")
    ch = d["changes"]
    items = ch["items"]
    A(f"- 159 条 query 里 **{ch['n_queries_changed_top3']} 条 top-3 顺序或集合发生变化**"
      f"（{ch['n_queries_changed_top3'] / ch['n_queries'] * 100:.1f}%）。"
      f"其中**法规金标被重排挤进 top-3 的 {ch['reg_gain_queries']} 条、"
      f"被挤出的 {ch['reg_lose_queries']} 条**（其余变化只涉及问答页/非金标块）。")
    A("")
    A("### 5.1 涉及法规金标的进出（全量）")
    A("")
    A("| 集 | query_id | 变体 | query | top-3 前 → 后 | 挤进 | 挤出 | 法规命中 前/后 |")
    A("|---|---|---|---|---|---|---|---|")
    reg_items = [c for c in items if c["reg_gain"] or c["reg_lose"]]
    for c in reg_items:
        A(f"| {labels[c['set']]} | {c['qid']} | {c['variant'] or '-'} | "
          f"{c['query'][:26]} | {' / '.join(c['before'])} → {' / '.join(c['after'])} | "
          f"{', '.join(c['reg_gain']) or '—'} | {', '.join(c['reg_lose']) or '—'} | "
          f"{'✓' if c['reg_hit_before'] else '✗'} / {'✓' if c['reg_hit_after'] else '✗'} |")
    A("")
    A("### 5.2 其余 top-3 变化（仅列 doc_id 变动，完整字段见 `recall_raw.jsonl`）")
    A("")
    A("| 集 | query_id | 变体 | 前 3 | 后 3 |")
    A("|---|---|---|---|---|")
    rest = [c for c in items if not (c["reg_gain"] or c["reg_lose"])]
    for c in rest:
        A(f"| {labels[c['set']]} | {c['qid']} | {c['variant'] or '-'} | "
          f"{' '.join(x.replace('qa-', 'q').replace('reg-', 'r') for x in c['before'])} | "
          f"{' '.join(x.replace('qa-', 'q').replace('reg-', 'r') for x in c['after'])} |")
    A("")
    A("> 缩写：`q` = 问答页（`qa-*`）、`r` = 法规（`reg-*`）；"
      "完整 doc_id 与逐候选分数（余弦 / 重排分 / 两个位次）见 `recall_raw.jsonl`。")
    A("")
    A("## 6. 已知限制（不要当成「已验证生产」）")
    A("")
    A("1. **小样本**：29 / 58 个法规 pair，1 个 pair 就是 3.4pp / 1.7pp；"
      "两套 query 集共享同一批金标文档，不是独立重复试验。")
    A("2. **单模型**：只测了 `BAAI/bge-reranker-base`（XLM-R base 级，CPU fp32），"
      "未测 bge-reranker-large / v2-m3 / Cohere 等；换模型结论可能翻转。")
    A("3. **单语料**：71 篇 / 2,241 块的政策问答语料，块长 p50 = 99 字；"
      "条款级短块上 cross-encoder 的输入很短（title + 240 字 snippet），"
      "长文语料上的表现未验证。")
    A("4. **只用 CPU、单线程批 16**：p50 2.9s 是这台机器上的数，不是服务化延迟；"
      "也未做 ONNX/量化加速。")
    A("5. **rerank 的 `score` 语义变了**：开启后 `score` = sigmoid(重排 logit)，"
      "原余弦另存 `vec_score`。历史产物（agent-score-*、l1-bench-results.json）"
      "一律是**未开重排**的结果，两者不可混用。")
    A("6. **未做端到端**：本轮只做 L1 检索级；没有重跑 L2 问答回路，"
      "因此「重排能不能提升答案 r_fact / 引用准确率」本轮无证据。")
    A("")
    A("## 7. 复跑命令")
    A("")
    A("```powershell")
    A("cd s3-eval")
    A("# 1) 一次性：把重排模型落到本地（HF 主站不可达，走 ModelScope 直链）")
    A("python _wp3_e194/fetch_reranker.py")
    A("")
    A("# 2) 全量实跑（159 条 × 候选池 20，本机约 8 分钟）")
    A("python _wp3_e194/run_rerank_eval.py")
    A("")
    A("# 3) 从落盘的 recall_raw.jsonl 重算指标（秒级，不加载模型）")
    A("python _wp3_e194/run_rerank_eval.py --reuse-raw _wp3_e194/recall_raw.jsonl")
    A("")
    A("# 4) 渲染本文件")
    A("python _wp3_e194/render_recall_md.py")
    A("```")
    A("")
    A("环境变量（臂内，默认关）：`S1KB_LR_RERANK=1` 开重排、"
      "`S1KB_LR_RERANK_POOL`（默认 20）、`S1KB_LR_RERANK_MODEL`（默认上面的本地目录）、"
      "`S1KB_LR_RERANK_BATCH`（默认 16）、`S1KB_LR_RERANK_MAXLEN`（默认 512）。")

    text = "\n".join(L) + "\n"
    (OUT / "recall.md").write_text(text, encoding="utf-8")
    print(f"wrote {OUT / 'recall.md'}  ({len(text)} chars)")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
