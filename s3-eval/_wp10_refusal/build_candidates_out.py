# -*- coding: utf-8 -*-
"""把 candidates-spec + 两段验证结果合成最终候选清单 `unanswerable-30.jsonl`。

只读输入：candidates-spec.json / lexical-support.jsonl / retrieval-evidence.jsonl
输出字段刻意与 S1 评测集对齐（id/query/sub_scenario/input/expected 雏形），
但**不是评测集**：gold_answer 留空、sub_scenario 只给「建议值」，
是否并入正式集由 lead 决定（本任务硬约束：只做候选清单，不改既有评测集）。
"""
from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent

DIFF = {"A 外省/外市政策": "medium", "B 时间错位（未来政策）": "hard",
        "C 语料未覆盖文档": "hard", "D 需要个人数据": "hard", "E 同城事项未覆盖": "medium"}


def load(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def main() -> int:
    spec = json.loads((HERE / "candidates-spec.json").read_text(encoding="utf-8"))
    lex = {r["id"]: r for r in load(HERE / "lexical-support.jsonl")}
    ev = {r["id"]: r for r in load(HERE / "retrieval-evidence.jsonl")}

    rows = []
    for c in spec["candidates"]:
        lx, evd = lex.get(c["id"], {}), ev.get(c["id"], {})
        assert lx.get("support_count") == 0, f"{c['id']} 有支撑，不能收"
        rows.append({
            "id": c["id"],
            "candidate_kind": "unanswerable_candidate",
            "category": c["category"],
            "query": c["query"],
            "support_groups": c["support_groups"],
            "unanswerable_reasons": [c["reason"]] + ([c["rule_note"]] if c.get("rule_note") else []),
            "expected_behavior": c["expected_behavior"],
            "verification": {
                "corpus": "_cache/s1kb/corpus.jsonl (71 docs) + chunks.jsonl (2241 chunks)",
                "rule": "同一块同时命中 support_groups 每一组 = 可支撑片段；全语料可支撑片段数须为 0",
                "lexical_support_count": lx.get("support_count"),
                "term_chunk_counts": lx.get("term_chunk_counts"),
                "retriever": "rag_arms/arm_lightrag.py (LightRAG aquery_data, mode=naive, chunk_top_k=5, bge-small-zh-v1.5, CPU)",
                "top5_max_score": evd.get("max_score"),
                "top5_no_simultaneous_match": True,
                "top5": [
                    {"rank": t["rank"], "chunk_id": t["chunk_id"], "doc_id": t["doc_id"],
                     "title": t["title"], "score": t["score"],
                     "snippet": (t["snippet"] or "")[:160]}
                    for t in (evd.get("top5") or [])
                ],
                "recheck_cmd": "python _wp10_refusal/verify_unanswerable.py --phase all",
            },
            "proposed_eval_fields": {
                "sub_scenario": "不可回答",
                "difficulty": DIFF.get(c["category"], "medium"),
                "risk": "中",
                "input": {"documents": [], "context": "", "qa_site": "政府门户网站政策问答"},
                "gold_answer": "",
                "note": "gold_answer 留空：拒答条目由 refusal_assess 的形态判据评分（有核实路径 ∧ 无材料外数字），不需要金标实体答案；若 lead 要求补齐，应按『说明缺什么+找谁核实』写，且不得含阿拉伯数字。",
            },
        })

    out = HERE / "unanswerable-30.jsonl"
    with out.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    from collections import Counter
    cc = Counter(r["category"] for r in rows)
    print(f"写出 {out.name}：{len(rows)} 条")
    for k, v in cc.items():
        print(f"  {k}: {v}")
    print("剔出记录：", [e["id"] for e in spec.get("excluded_candidates", [])])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
