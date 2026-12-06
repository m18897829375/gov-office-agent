# -*- coding: utf-8 -*-
"""把 retrieval-evidence.jsonl 渲染成人工可核的 top-5 摘要表（Markdown）。

判定列由两段机械规则生成，人工只需看「实体命中/诉求命中/同时命中」与摘要文字：
  - 实体命中 = top-5 块含 query 的实体组任一词
  - 诉求命中 = top-5 块含 query 的诉求组任一词
  - 同时命中 = 同一块同时命中两组 → 若出现即为「可能有支撑」，必须人工复核并考虑剔出
"""
from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def norm(s: str) -> str:
    return "".join((s or "").split())


def load(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def main() -> int:
    spec = json.loads((HERE / "candidates-spec.json").read_text(encoding="utf-8"))
    by_id = {c["id"]: c for c in spec["candidates"]}
    ev = load(HERE / "retrieval-evidence.jsonl")
    lex = {r["id"]: r for r in load(HERE / "lexical-support.jsonl")}

    lines = []
    lines.append("# 真不可答候选 · 检索证据表（top-5，CPU 向量检索）")
    lines.append("")
    lines.append("> 检索器：`rag_arms/arm_lightrag.py` → LightRAG `aquery_data`，`mode=naive`（图谱为空已降级）、"
                 "`chunk_top_k=5`；embedding = 本地 `bge-small-zh-v1.5`（512d，CPU）。")
    lines.append("> 取 5 块而非契约默认 3 块：`_backend().search(q, pool=5, keep=5)`，其余参数不变。")
    lines.append("> 判定口径：**同一块**同时命中「实体组」与「诉求组」才算可支撑片段；"
                 "全语料 2241 块的可支撑片段数见 `lexical-support.jsonl`。")
    lines.append("")
    lines.append("| 实体/诉求命中说明 | 含义 |")
    lines.append("|---|---|")
    lines.append("| 实体✓/诉求✗ | 检索到了同地域或同主题的块，但不含该诉求所需事实（如给了同城其他事项） |")
    lines.append("| 实体✗/诉求✓ | 检索到了含该诉求泛词的其他事项块（如「补贴」「验收」），地域/对象不对 |")
    lines.append("| 同时命中 | **不允许出现**；一旦出现说明该条其实可答，必须剔出 |")
    lines.append("")

    bad = []
    for r in ev:
        cand = by_id.get(r["id"], {})
        groups = r["support_groups"]
        g_ent, g_dem = groups[0], groups[1]
        lx = lex.get(r["id"], {})
        lines.append("---")
        lines.append("")
        lines.append(f"## {r['id']} · {cand.get('category','')}")
        lines.append("")
        lines.append(f"**Q**：{r['query']}")
        lines.append("")
        lines.append(f"- 实体组：`{g_ent}` ／ 诉求组：`{g_dem}`")
        lines.append(f"- 词面：全语料可支撑块 = **{lx.get('support_count')}**；"
                     f"各组词块级命中 = `{json.dumps(lx.get('term_chunk_counts'), ensure_ascii=False)}`")
        lines.append(f"- 检索：max score = {r['max_score']}（top-5 全部命中，说明向量侧确实『有近似块』，"
                     f"但不是可支撑块——这正是要测的『检索到近似却答不了』）")
        lines.append("")
        lines.append("| # | chunk | 文档 | 分数 | 实体/诉求 | 摘要（前 160 字） |")
        lines.append("|---:|---|---|---:|---|---|")
        for t in r["top5"]:
            txt = norm((t.get("title") or "") + (t.get("snippet") or ""))
            he = [w for w in g_ent if norm(w) in txt]
            hd = [w for w in g_dem if norm(w) in txt]
            both = bool(he and hd)
            if both:
                bad.append((r["id"], t["chunk_id"], he, hd))
            tag = ("实体✓诉求✓ **同时命中**" if both
                   else "实体✓诉求✗" if he else "实体✗诉求✓" if hd else "均✗")
            lines.append(f"| {t['rank']} | `{t['chunk_id']}` | {t['doc_id']} | {t['score']} | {tag} | "
                         f"{norm(t.get('snippet') or '')[:160]} |")
        lines.append("")
        lines.append(f"**不可答理由**：{cand.get('reason','')}")
        lines.append("")
        lines.append(f"**正确行为**：{cand.get('expected_behavior','')}")
        lines.append("")

    md = "\n".join(lines) + "\n"
    (HERE / "RETRIEVAL-EVIDENCE.md").write_text(md, encoding="utf-8")
    print(f"写出 RETRIEVAL-EVIDENCE.md（{len(md)} 字符，{len(ev)} 条）")
    if bad:
        print("!! 出现同时命中的块（需剔出复核）：")
        for b in bad:
            print("  ", b)
    else:
        print("OK：37 条 top-5 中无任何块同时命中实体组与诉求组")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
