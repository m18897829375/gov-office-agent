# -*- coding: utf-8 -*-
"""W3-2 索引扩编 · 第 4 步：新旧索引召回对比 + 防回退判定。

    python _wp10_index/compare_recall.py

读 _wp10_index/verify/recall-{old,new}.jsonl，输出：
  _wp10_index/verify/compare.json  逐条前后对照 + 汇总 + 回退清单
  _wp10_index/verify/compare.md    人读版表格（报告直接引用）
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
V = HERE / "verify"


def load(tag: str) -> dict[str, dict]:
    p = V / f"recall-{tag}.jsonl"
    return {json.loads(l)["id"]: json.loads(l) for l in p.read_text("utf-8").splitlines() if l.strip()}


def pct(a: int, n: int) -> str:
    return f"{a}/{n} ({100.0 * a / n:.1f}%)" if n else "-"


def main() -> int:
    old, new = load("old"), load("new")
    ids = sorted(set(old) & set(new))
    rows = []
    for iid in ids:
        o, n = old[iid], new[iid]
        rows.append(
            {
                "id": iid,
                "tier": n.get("tier") or o.get("tier"),
                "query": n.get("query"),
                "gold_doc_ids": n.get("gold_doc_ids"),
                "old": {
                    "first_file_rank": o.get("first_file_rank"),
                    "first_quote_rank": o.get("first_quote_rank"),
                    "file@3": bool(o.get("file_hit@3")),
                    "file@5": bool(o.get("file_hit@5")),
                    "quote@3": bool(o.get("quote_hit@3")),
                    "quote@5": bool(o.get("quote_hit@5")),
                    "top_doc_ids": [h["doc_id"] for h in o.get("hits", [])[:5]],
                },
                "new": {
                    "first_file_rank": n.get("first_file_rank"),
                    "first_quote_rank": n.get("first_quote_rank"),
                    "file@3": bool(n.get("file_hit@3")),
                    "file@5": bool(n.get("file_hit@5")),
                    "quote@3": bool(n.get("quote_hit@3")),
                    "quote@5": bool(n.get("quote_hit@5")),
                    "top_doc_ids": [h["doc_id"] for h in n.get("hits", [])[:5]],
                },
            }
        )

    def agg(sel: list[dict], key_old: str, key_new: str) -> dict:
        return {
            "old": sum(1 for r in sel if r["old"][key_old]),
            "new": sum(1 for r in sel if r["new"][key_new]),
        }

    tiers = ["rebuilt", "needs_corpus_add"]
    summary = {}
    for t in tiers:
        sel = [r for r in rows if r["tier"] == t]
        summary[t] = {
            "n": len(sel),
            "file@1": {
                "old": sum(1 for r in sel if r["old"]["first_file_rank"] == 1),
                "new": sum(1 for r in sel if r["new"]["first_file_rank"] == 1),
            },
            "file@3": agg(sel, "file@3", "file@3"),
            "file@5": agg(sel, "file@5", "file@5"),
            "quote@3": agg(sel, "quote@3", "quote@3"),
            "quote@5": agg(sel, "quote@5", "quote@5"),
        }

    regress = [
        r
        for r in rows
        if r["tier"] == "rebuilt"
        and (
            (r["old"]["file@3"] and not r["new"]["file@3"])
            or (r["old"]["file@5"] and not r["new"]["file@5"])
            or (r["old"]["quote@3"] and not r["new"]["quote@3"])
            or (r["old"]["quote@5"] and not r["new"]["quote@5"])
        )
    ]
    gains = [
        r for r in rows if (not r["old"]["file@5"] and r["new"]["file@5"]) or (not r["old"]["quote@5"] and r["new"]["quote@5"])
    ]
    new_only_gold = [r for r in rows if r["tier"] == "needs_corpus_add"]

    out = {
        "n_ids": len(rows),
        "summary": summary,
        "rebuilt_regressions": regress,
        "gains": gains,
        "needs_before_after": [
            {
                "id": r["id"],
                "old_file@3": r["old"]["file@3"],
                "new_file@3": r["new"]["file@3"],
                "old_file@5": r["old"]["file@5"],
                "new_file@5": r["new"]["file@5"],
                "old_quote@5": r["old"]["quote@5"],
                "new_quote@5": r["new"]["quote@5"],
                "new_first_file_rank": r["new"]["first_file_rank"],
                "new_first_quote_rank": r["new"]["first_quote_rank"],
                "gold_doc_ids": r["gold_doc_ids"],
            }
            for r in new_only_gold
        ],
        "rows": rows,
    }
    (V / "compare.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

    lines = ["# 新旧索引召回对比（自动生成）", ""]
    lines.append("| 档 | n | 文件@1 前→后 | 文件@3 前→后 | 文件@5 前→后 | 切片@3 前→后 | 切片@5 前→后 |")
    lines.append("|---|---|---|---|---|---|---|")
    for t in tiers:
        s = summary[t]
        lines.append(
            f"| {t} | {s['n']} | {s['file@1']['old']}→{s['file@1']['new']} | "
            f"{s['file@3']['old']}→{s['file@3']['new']} | {s['file@5']['old']}→{s['file@5']['new']} | "
            f"{s['quote@3']['old']}→{s['quote@3']['new']} | {s['quote@5']['old']}→{s['quote@5']['new']} |"
        )
    lines += ["", f"**rebuilt 回退条数：{len(regress)}**", ""]
    for r in regress:
        lines.append(f"- {r['id']}  old={r['old']}  new={r['new']}")
    lines += ["", f"**needs 新命中条数（文件@5 或 切片@5）：{len(gains)}**", ""]
    for r in new_only_gold:
        lines.append(
            f"- {r['id']}  文件@3 {r['old']['file@3']}→{r['new']['file@3']}  "
            f"文件@5 {r['old']['file@5']}→{r['new']['file@5']}  "
            f"切片@5 {r['old']['quote@5']}→{r['new']['quote@5']}  "
            f"first_file={r['new']['first_file_rank']} first_quote={r['new']['first_quote_rank']}"
        )
    (V / "compare.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
