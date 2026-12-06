# -*- coding: utf-8 -*-
"""生成 gold-v2-report.md + spotcheck-sample.md（读 v2 与 evidence，纯只读+写报告）。"""
import json
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

DIR = Path(__file__).resolve().parent
V2 = DIR / "eval-100-set-v2.jsonl"
EV = DIR / "citation-evidence.jsonl"
OUT_R = DIR / "gold-v2-report.md"
OUT_S = DIR / "spotcheck-sample.md"
SAMPLE_N = 22
SEED = 20261130


def load(p):
    return [json.loads(l) for l in p.read_text("utf-8").splitlines() if l.strip()]


def short(s, n=64):
    s = re.sub(r"\s+", " ", s or "")
    return s if len(s) <= n else s[: n - 1] + "…"


def main() -> int:
    v2 = load(V2)
    ev = load(EV)
    by_item = defaultdict(list)
    for e in ev:
        by_item[e["id"]].append(e)

    tier_items = Counter(x["gold_tier_v2"] for x in v2)
    tier_cites = Counter(e["tier"] for e in ev)
    role_tier = Counter((x.get("role", "?"), x["gold_tier_v2"]) for x in v2)
    role_cites = Counter()
    for x in v2:
        for e in by_item[x["id"]]:
            role_cites[(x.get("role", "?"), e["tier"])] += 1

    n = len(v2)
    n_c = len(ev)
    rebuilt_items = tier_items["rebuilt"]
    rebuilt_cites = tier_cites["rebuilt"]
    subs = [e for e in ev if e.get("page_substitute")]
    subs_rebuilt = [e for e in subs if e["tier"] == "rebuilt"]
    art_switch = [e for e in ev if "与正文不符" in (e.get("note") or "")]
    low = [e for e in ev if e["tier"] == "rebuilt" and (e.get("quote_score") or 0) < 0.15]
    # 纯文件/条款口径：rebuilt 且没有任何页面替代
    sub_items = {e["id"] for e in subs_rebuilt}
    pure_items = [x for x in v2 if x["gold_tier_v2"] == "rebuilt" and x["id"] not in sub_items]
    pure_cites = [e for e in ev if e["tier"] == "rebuilt" and not e.get("page_substitute")]

    L = []
    A = L.append
    A("# S1 金标引用重建 v2（工作四·翻身路径，第一阶段）")
    A("")
    A(f"- 输入：`_wp7_e198/eval-100/eval-100-set.jsonl`（100 条，**未改动**）")
    A(f"- 输出：`_wp10_gold/eval-100-set-v2.jsonl`（100 条，新增 `required_citations_v2`，原字段保留）")
    A(f"- 复核：`python _wp10_gold/gold_rebuild_check.py`（exit 0 = rebuilt 档全部命中）")
    A(f"- 生成：build_gold.py（候选/引文自动重建）+ gold_rebuild_check.py（独立复查）")
    A("")
    A("## 1. 三档统计")
    A("")
    A("| 档位 | 条目数 | 占比 | 引用条数 | 占比 |")
    A("|---|---|---|---|---|")
    for t, cn in (("rebuilt", "rebuilt（文件+条款+可逐字命中 quote）"),
                  ("needs_corpus_add", "needs_corpus_add（官方正文未入库，给 URL+拟加片段）"),
                  ("unanswerable_by_corpus", "unanswerable_by_corpus（无官方正文）")):
        A(f"| {cn} | {tier_items[t]} | {tier_items[t]/n:.0%} | {tier_cites[t]} | {tier_cites[t]/max(n_c,1):.0%} |")
    A(f"| **合计** | **{n}** | 100% | **{n_c}** | 100% |")
    A("")
    A("按来源分（existing=原 73 条正式集条目，proposed=27 条拟新增）：")
    A("")
    A("| role | rebuilt | needs_corpus_add | unanswerable |")
    A("|---|---|---|---|")
    for r in ("existing", "proposed"):
        A(f"| {r} | {role_tier[(r,'rebuilt')]} | {role_tier[(r,'needs_corpus_add')]} | "
          f"{role_tier[(r,'unanswerable_by_corpus')]} |")
    A("")
    A("## 2. 重建后理论 strict 上限")
    A("")
    A("口径：`score_s1_eval_v2.py` 的 `r_citation` 只取金标里的《文件名》，要求在输出里按"
      "去标点归一化后成为子串。所以「上限」= 金标引用名是**模型可复现的库内文件名/条款**的那部分。")
    A("")
    A(f"- 现状（E198 实测）：strict r_citation = **15.8%**，根因是 57 条引用写成「页面标题级」"
      f"（`E线问答·…（荆州市人民政府网）`），语料里没有可复制串。")
    A(f"- 重建后**按条上限** = rebuilt {rebuilt_items}/{n} = **{rebuilt_items/n:.1%}**"
      f"（这些条目的每一条引用都已落在 chunks.jsonl 内的文件上）")
    A(f"- 重建后**按引用上限** = rebuilt {rebuilt_cites}/{n_c} = **{rebuilt_cites/n_c:.1%}**")
    A(f"- 其中**纯文件/条款口径**（不含「文件→问答页」替代）="
      f"**{len(pure_items)}/{n} = {len(pure_items)/n:.1%}**（按条）、"
      f"**{len(pure_cites)}/{n_c} = {len(pure_cites)/n_c:.1%}**（按引用）")
    A(f"  差额 {len(subs_rebuilt)} 条引用 / {len(sub_items)} 条 item 是"
      f"**页面替代**：原引用文件正文不在库，改引该条目的官方问答页（引文在页内逐字命中）。"
      f"这类仍可被 strict 命中，但引的不是原文件，人工抽检时要特别看。")
    A(f"- 若把 `needs_corpus_add` 的 {tier_cites['needs_corpus_add']} 条引用"
      f"（{tier_items['needs_corpus_add']} 条 item）的官方正文补进语料 → 理论上限 **100%**"
      f"（按引用）/ **100%**（按条）；补语料后 strict 上限提升 +"
      f"{(n_c-tier_cites['rebuilt'])/n_c:.1%}（按引用）。")
    A("")
    A("也就是说：**不补语料，S1 的 strict r_citation 天花板约 "
      f"{rebuilt_items/n:.0%}（按条）/ {rebuilt_cites/n_c:.0%}（按引用）**；"
      "要把「引用可回溯」真正测到 95% 以上，必须补 §4 的语料。")
    A("")

    A("## 3. 重建规则与证据口径")
    A("")
    A("- 归一化：去掉所有空白（含全角空格/NBSP）后逐字比对；命中位置 = 归一化文本里的字符偏移。")
    A("- 条款号：只取正文**行首序号**（`第X条` / `一、小标题` / `（一）`），不从行内引用里猜；"
      "原文写 `#第X条` 但该文件里没有这一条时，改引正文里最贴合金标的条目并打 `article_note`。")
    A("- quote：由正文切片生成（整句窗口，≤130 字），再用归一化子串校验；校验不过整条不进 v2。")
    A("- 页面级引用（原「E线问答·…（荆州市人民政府网）」这类）：重建为"
      "**该问答页在语料里的真实标题** + 页内可逐字命中的答案段，条款号留空（问答页无条款）。")
    A("")
    A("## 4. needs_corpus_add：要补进语料的官方页/文")
    A("")
    need = [e for e in ev if e["tier"] == "needs_corpus_add"]
    by_host = defaultdict(list)
    for e in need:
        m = re.match(r"^https?://([^/]+)", e.get("source_url") or "")
        by_host[m.group(1) if m else "?"].append(e)
    A(f"共 **{len(need)} 条引用 / {len(set(e['id'] for e in need))} 条 item**，"
      f"分布在 {len(by_host)} 个官方站。每条都给 URL 与**已在该页逐字核对过的 snippet**。")
    uniq = {e["source_url"] for e in need if e.get("source_url")}
    idx_only = {e["source_url"] for e in need if "index_only" in (e.get("note") or "")}
    A("")
    A(f"去重后需新增 **{len(uniq)} 个文档** = {len(uniq) - len(idx_only)} 个「需抓正文」"
      f" + {len(idx_only)} 个「只需并入索引」（正文已在 s1b 索引里）。"
      f"补完这 {len(uniq)} 个文档，strict 上限即到 100%。")
    A("")
    A("| 站点 | 条数 | 覆盖 item |")
    A("|---|---|---|")
    for h, es in sorted(by_host.items(), key=lambda kv: -len(kv[1])):
        A(f"| {h} | {len(es)} | {len(set(e['id'] for e in es))} |")
    A("")
    A("逐条清单见 `citation-evidence.jsonl`（`tier=needs_corpus_add` 的行含 `source_url` + `quote`）。")
    A("")
    A("**只并入索引即可（正文已在 s1b 索引，无需再抓）**：")
    idx = [e for e in need if "index_only" in (e.get("note") or "")]
    for e in idx:
        A(f"- `{e['id']}` {e['file']} — {e['source_url']}")
    if not idx:
        A("- （无）")
    A("")

    A("## 5. 逐条表（100 条）")
    A("")
    A("| id | role | tier | 重建后的引用 | 条款号 | quote（截断） |")
    A("|---|---|---|---|---|---|")
    for x in v2:
        es = by_item[x["id"]]
        cites = "；".join(e["cite"] or "—" for e in es)
        arts = "；".join((e["article"] or "—") for e in es)
        q = short(es[0]["quote"] if es else "", 40)
        A(f"| {x['id']} | {x.get('role','')} | {x['gold_tier_v2']} | {short(cites,80)} | {short(arts,30)} | {q} |")
    A("")

    A("## 6. 需要人工复核的点")
    A("")
    A(f"1. **条款号改动 {len(art_switch)} 条**（原文条款号与文件正文不符，已按正文改引并留 note）：")
    for e in art_switch:
        A(f"   - `{e['id']}` {e['cite']} — {e['note']}")
    A(f"2. **文件→问答页替代 {len(subs)} 条**（原引用文件正文不在库/取不到，改引含该文件名的官方问答页；"
      "引文在页内逐字命中）：")
    for e in subs[:45]:
        A(f"   - `{e['id']}` {short(e['cite'],70)}")
    A(f"3. **引文偏弱 {len(low)} 条**（quote 与金标 bigram F1 < 0.15，逐字命中但支撑力弱，优先人工看）：")
    for e in low:
        A(f"   - `{e['id']}` {short(e['cite'],50)} → {short(e['quote'],50)}")
    A("")
    A("## 7. 其他发现")
    A("")
    unans = [x for x in v2 if x["gold_tier_v2"] == "unanswerable_by_corpus"]
    A(f"- `unanswerable_by_corpus` = **{len(unans)} 条**。100 条全都有官方 answer_url，"
      f"因此不存在「确无官方文件」的条目；原集 5 条 `sub_scenario=不可回答` 的条"
      f"（0006/0013/0014/prop-0002/prop-0010）金标答案其实都有实质内容，"
      f"是**标注口径问题**（标成不可回答但原文给了明确答复），建议 lead 改 sub_scenario。")
    A(f"- 原 `required_citations` 里 57 条是页面标题级、16/100 的文件真在语料里；"
      f"重建后有 {rebuilt_items} 条 item 的引用 100% 落在库内文件上。")
    A("")
    OUT_R.write_text("\n".join(L) + "\n", encoding="utf-8")

    # ---------------- 抽检包 ----------------
    pool = [x for x in v2 if x["gold_tier_v2"] != "unanswerable_by_corpus"]
    rnd = random.Random(SEED)
    pick = rnd.sample(pool, min(SAMPLE_N, len(pool)))
    S = []
    B = S.append
    B(f"# 金标引用重建 v2 · 人工抽检包（{len(pick)}/{len(pool)} ≈ {len(pick)/len(pool):.0%}，seed={SEED}）")
    B("")
    B("复核方法：把 `quote` 与 `file` 列拿去 `_cache/s1kb/corpus.jsonl` 对应 doc 正文里逐字找"
      "（或直接看 `match.context` 的 40 字上下文）。归一化 = 去所有空白。")
    B("")
    B("| # | id | tier | 文件（doc_id） | 条款号 | quote | 位置(offset) | 上下文40字 |")
    B("|---|---|---|---|---|---|---|---|")
    for i, x in enumerate(pick, 1):
        for e in by_item[x["id"]]:
            f = e["file"] + (f"（{e['doc_id']}）" if e.get("doc_id") else "")
            ctx = short((e.get("match") or {}).get("context", ""), 40)
            B(f"| {i} | {x['id']} | {e['tier']} | {short(f,46)} | {e['article'] or '—'} | "
              f"{short(e['quote'],60)} | {(e.get('match') or {}).get('offset','—')} | {ctx} |")
    B("")
    B("一键复查全部 123 条：`python _wp10_gold/gold_rebuild_check.py`")
    OUT_S.write_text("\n".join(S) + "\n", encoding="utf-8")

    print(f"report -> {OUT_R.name}  spotcheck -> {OUT_S.name} ({len(pick)} items)")
    print(f"tiers={dict(tier_items)} cites={dict(tier_cites)} subs={len(subs)} switch={len(art_switch)} low={len(low)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
