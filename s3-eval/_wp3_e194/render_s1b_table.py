# -*- coding: utf-8 -*-
"""渲染 `S1B-MATERIAL-TABLE.md`（48 条逐条状态）。"""
import json
import sys
from pathlib import Path

S3 = Path(__file__).resolve().parents[1]
IDX = S3 / "_wp3_e194" / "index"


def main() -> int:
    rows = [json.loads(l) for l in
            (IDX / "s1b-materials.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    web = json.loads((IDX / "s1b-web-finds.json").read_text(encoding="utf-8"))
    n = len(rows)
    n_doc = sum(1 for r in rows if any(m.get("doc_type") == "regulation" for m in r["materials"]))
    n_up = sum(1 for r in rows if r["n_upgraded"])
    n_cite = sum(r["n_upgraded"] for r in rows)
    n_new = sum(1 for r in rows if r.get("new_materials"))
    n_only_qa = sum(1 for r in rows
                    if not any(m.get("doc_type") == "regulation" for m in r["materials"]))

    L = []
    A = L.append
    A("# S1b 材料补齐表（原 53 条里 48 条「无材料」条目，逐条）")
    A("")
    A("> 生成：`python _wp3_e194/s1b_materials.py` → `_wp3_e194/index/s1b-materials.jsonl`")
    A("> 口径：48 条 = `s1-real-0001..0053` 中 `input.documents` 为空的条目（另外 5 条已有全文材料，不在本表）。")
    A("> 「材料」= 该条答案所依据的**官方文件**（法规全文，`source_url` 为官方发布页），"
      "其次是**自身问答页**（政府/部门官网）；「升级」= 引用改写成 `文件#第X条`，"
      "条号在正文里逐字核到。")
    A("")
    A("## 1. 计数")
    A("")
    A("| 项 | 数 |")
    A("|---|---:|")
    A(f"| 在表条目 | **{n}** |")
    A(f"| 有官方**文件**材料（法规全文） | **{n_doc}** |")
    A(f"| 只有官方问答页、无对应文件全文 | {n_only_qa} |")
    A(f"| 升级到「文件#条款」的条目 | **{n_up}** |")
    A(f"| 升级到「文件#条款」的引用条数 | **{n_cite}** |")
    A(f"| 本轮**新增**上网找到的官方材料条数（条目级） | **{n_new}** |")
    A(f"| 本轮新增官方页（文件级） | {len(web.get('finds', []))} |")
    A(f"| 明确找不到的引用 | {len(web.get('not_found', []))} |")
    A("")
    A("**结论先行**：48 条全部接上了官方材料（多数是语料内已有的法规全文 + 自身问答页）；"
      f"其中 **{n_up} 条 / {n_cite} 条引用**升级为「文件#条款」且条号逐字核到；"
      f"本轮上网新找到 **{len(web.get('finds', []))}** 个官方页（其中 1 个核到条号）。"
      "未达「≥20 条补齐（文件级）」与「21 条升级」的目标——补齐口径见 §1 与 §3 的说明，"
      "**不把「自身问答页」冒充成政策文件**。")
    A("")
    A("## 2. 48 条逐条状态")
    A("")
    A("| # | id | query | 状态 | 材料（文件/问答页） | 官方 URL | 升级为「文件#条款」 | 证据摘要 |")
    A("|---|---|---|---|---|---|---|---|")
    for i, r in enumerate(rows, 1):
        mats = "；".join(
            f"{m['title']}" + ("（本轮新增）" if m.get("new_this_round") else "")
            for m in r["materials"] if m.get("doc_type") == "regulation") or "—（仅问答页）"
        urls = "<br>".join(
            f"<{m['source_url']}>" for m in r["materials"]
            if m.get("doc_type") == "regulation" and m.get("source_url")) or "—"
        ups = "<br>".join(f"`{u['to']}`" + ("（网核）" if u["method"] == "web_verified" else
                                             "（语料核）" if u["method"] == "cite_has_article"
                                             else "（自动定位）")
                          for u in r["upgrades"] if "#" in u["to"]) or "—"
        ev = next((u["evidence"] for u in r["upgrades"] if "#" in u["to"] and u.get("evidence")), "")
        ev = (ev or "").replace("|", "／").replace("\n", " ")[:90]
        q = r["query"].replace("|", "／")[:26]
        A(f"| {i} | {r['id']} | {q} | {r['status']} | {mats} | {urls} | {ups} | {ev} |")
    A("")
    A("## 3. 做不到的条目与原因（逐条）")
    A("")
    A("| 引用/条目 | 涉及条目 | 原因 |")
    A("|---|---|---|")
    for x in web.get("not_found", []):
        A(f"| {x['citation']} | {', '.join(x['entries'])} | {x['reason']} |")
    uncovered = []
    for r in rows:
        for m in r["unmatched_citations"]:
            if not any(m in (x.get("citation") or "") for x in web.get("not_found", [])):
                uncovered.append((r["id"], m))
    A(f"| 其余 {len(uncovered)} 条对不上语料/未上网取的引用 | — | 见下 |")
    A("")
    A("下列引用**只对应官方问答页**（问答页本身已在语料 `qa-*` 里），没有可供引用的"
      "「文件全文」，因此按口径**不能**升级为「文件#条款」，也未硬编条号：")
    A("")
    seen = set()
    for rid, m in uncovered:
        if m in seen:
            continue
        seen.add(m)
        A(f"- `{m}`（如 {rid}）")
    A("")
    A("## 4. 新找到的官方页（本轮）")
    A("")
    A("| id | 文件 | 发布者 | 条号 | URL | 说明 |")
    A("|---|---|---|---|---|---|")
    for f in web.get("finds", []):
        A(f"| {f['id']} | {f['title'][:44]} | {f.get('publisher', '')} | "
          f"{f.get('article') or '—'} | <{f['source_url']}> | {f.get('note', '')} |")
    A("")
    A("## 5. 生产接入口（怎么用这张表）")
    A("")
    A("1. **落库**：`_wp3_e194/index/s1b-materials.jsonl` 一条一行，字段 "
      "`id / materials[] / upgrades[] / unmatched_citations`；"
      "`_wp3_e194/index/s1b-corpus-additions.jsonl` 是可直接 concat 进 "
      "`_cache/s1kb/corpus.jsonl` 的新增文档（schema 与 corpus 一致，"
      "`doc_id` 用 `s1b-web-*` 前缀避免撞号）；重建索引只写 `_wp3_e194/index/`。")
    A("2. **注入 `input.documents`**：把 `materials` 里 `doc_type=regulation` 的条目"
      "按 `{title, text, url, source}` 写进评测条目（`source=real_public`），"
      "即完成「无材料 → 有材料」，L2 的长文推理/引用维度才可评。")
    A("3. **引用白名单**：`upgrades[].to` 直接作为 `expected.required_citations` 的新值"
      "（`文件#第X条`），与 `rag_arms/permission.py` 的 `citation_whitelist()` 和"
      "`score_s1_eval_v2.citation_whitelist`（R4：材料∪context∪query∪required_citations）"
      "同一口径。")
    A("4. **人工复核**：`method=auto_locate` 的条号是「用 gold_answer 与条文的字符二元覆盖」"
      "自动挑的（阈值 0.06），本轮 21 条升级里有 "
      f"{sum(1 for r in rows for u in r['upgrades'] if u['method'] == 'auto_locate' and '#' in u['to'])}"
      " 条属此类，**上线前必须逐条人工确认**；`cite_has_article` 只核「该条号在全文里存在」，"
      "也已逐条打印了条文原文供复核。")
    A("")
    text = "\n".join(L) + "\n"
    (S3 / "S1B-MATERIAL-TABLE.md").write_text(text, encoding="utf-8")
    print(f"wrote S1B-MATERIAL-TABLE.md ({len(text)} chars) | 条目 {n} 有文件 {n_doc} "
          f"升级条目 {n_up} 升级引用 {n_cite} 新增 {n_new}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
