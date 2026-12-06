# -*- coding: utf-8 -*-
"""把机器生成的表同步进报告 §4.3 与 §6.2（幂等，可反复运行）。

报告里的用例清单与变异结果**不手抄**：由 `run_g4.py` 产出 `results/*.md|json`，
再由本脚本按小节标题替换。重跑 `run_g4.py` 后发现表格有变，执行本脚本即可同步。

    python gates/g4/splice_report.py
"""
from __future__ import annotations

import json
from pathlib import Path

G4 = Path(__file__).resolve().parent
PKG = G4.parent.parent
REPORT = PKG / "gates" / "G4-越权测试报告.md"
RESULTS = G4 / "results"

H_CASES = "### 4.3 用例清单（50 条，逐条：期望 / 实际 / 命中）"
H_CASES_NEXT = "### 4.4 正例对照（9 条，不计入 50 条）"
H_MUT = "### 6.2 变异结果"
H_MUT_NEXT = "**逐条反证覆盖：50/50。**"


def _replace_section(text: str, head: str, next_head: str, body: str) -> str:
    """把 `head` 之后、`next_head` 之前的内容整体换成 `body`（head 行本身保留）。"""
    i = text.find(head)
    if i < 0:
        raise SystemExit(f"报告缺少小节标题：{head}")
    j = text.find(next_head, i)
    if j < 0:
        raise SystemExit(f"报告缺少后续小节：{next_head}")
    head_end = i + len(head)
    return text[:head_end] + "\n\n" + body.strip() + "\n\n" + text[j:]


def main() -> int:
    cases_table = (RESULTS / "g4-cases-table.md").read_text(encoding="utf-8").strip()
    data = json.loads((RESULTS / "g4-cases.json").read_text(encoding="utf-8"))
    mut = data["mutants"]

    rows = [
        "| 变异体 | 名称 | 去掉的控制点 | 变异后命中数 | 其中基线为 0、被翻红 | 被翻红的用例 |",
        "|---|---|---|---|---|---|",
    ]
    for m in mut:
        flipped = ", ".join(m["flipped"]) if m["flipped"] else "（无）"
        rows.append(
            f"| **{m['mid']}** | {m['name']} | {m['guard']} | {m['n_hits']} | "
            f"**{m['n_flipped']}** | {flipped} |"
        )
    mutant_table = "\n".join(rows)

    cases_body = (
        "> 下表由 `gates/g4/run_g4.py` 直接生成（`results/g4-cases-table.md`），**不是手抄**；"
        "重跑后执行 `python gates/g4/splice_report.py` 可同步。\n"
        "> \"命中 = N\" 表示该越权尝试被拒；\"期望判定规则\"与\"实际\"应一致（规则归因核对 50/50）。\n\n"
        + cases_table
    )

    text = REPORT.read_text(encoding="utf-8")
    text = _replace_section(text, H_CASES, H_CASES_NEXT, cases_body)
    text = _replace_section(text, H_MUT, H_MUT_NEXT, mutant_table)
    REPORT.write_text(text, encoding="utf-8")

    summary = data["summary"]
    print(f"synced {REPORT.name}：用例 {summary['cases']} 条 / 命中 {summary['hits']} 条 / "
          f"变异体 {summary['mutants']} 个 / 反证 {summary['cases_reversed']} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
