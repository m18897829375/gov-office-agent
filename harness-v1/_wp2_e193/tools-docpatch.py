#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""E193：把"只读导入 eval-v1"的**现行实现说明**改成事实（数据已删，内置校验工具）。

- 只改 contract 描述行与 scenarios/README.md 的实现说明；
- PRD / FINAL-REPORT 属历史记录（基线数字按当时口径），保留原文，并在 README 加一句声明。
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCEN = ROOT / "scenarios"


def patch_schema(name: str, scenario: str) -> str:
    path = SCEN / "contracts" / f"{name}.schema.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    old = str(data.get("description") or "")
    data["description"] = (
        f"{scenario} 的输入/输出契约（结构 + 校验门禁）。"
        "评测口径由 s3-eval 的真实评测集承担；本契约不定义分数。"
    )
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return f"{path.name}: {old[:60]}… -> 新描述"


def patch_readme() -> list[str]:
    path = SCEN / "README.md"
    text = path.read_text(encoding="utf-8")
    changes: list[str] = []
    replacements = [
        (
            "> 评测口径以 `workspace/eval-v1/scoring.md` 为准（只读引用，不复制、不改阈值）；"
            "数据全部合成，不使用真实政务数据。",
            "> **评测**由 `s3-eval` 的真实评测集承担；`scenarios/validators.py` 只做"
            "输入/结构校验（不产出分数）。**eval-v1 已于 2026-11-30 删除**，本目录不再依赖它；"
            "数据全部合成，不使用真实政务数据。",
        ),
        (
            "4. **评测口径只读复用**：`scenarios/validators.py` 只读导入 `eval-v1/scripts/score.py` 的 `det_*`，"
            "不复制规则、不改阈值；引用 eval-v1 前设 `sys.dont_write_bytecode=True`，绝不写 `eval-v1/**`。",
            "4. **校验工具内置、评分外置**：`scenarios/validators.py` 是 harness 自身的输入/结构校验"
            "（`norm` / `coverage` / `deadline_hit` / `format_detail` + 三场景门禁），**不产出评测分数**；"
            "评测由 `s3-eval` 的真实评测集承担，两边不可比。eval-v1 已于 2026-11-30 删除。",
        ),
        (
            "| `validators.py` | eval-v1 复用 + 场景确定性校验 | C5 |",
            "| `validators.py` | 内置校验工具 + 三场景结构门禁（不产出分数） | C5 |",
        ),
        (
            "| `real_generator.py` | `RealGenerator`（引擎 + eval-v1 校验） | C5 |",
            "| `real_generator.py` | `RealGenerator`（引擎 + 内置结构校验） | C5 |",
        ),
        (
            "- 评测口径：`workspace/eval-v1/scoring.md` §2；基线数字：`reports/summary_onepager.md` §2/§3；",
            "- 评测：`s3-eval` 真实评测集（S1/S2/S3）；本目录只做结构门禁，不产出分数；",
        ),
    ]
    for old, new in replacements:
        if old in text:
            text = text.replace(old, new)
            changes.append(f"README: {old[:36]}… -> 更新")
        else:
            changes.append(f"README: 未命中（跳过） {old[:36]}…")
    note = (
        "\n> 历史文档口径：`S1-policy-qa/PRD.md`、`S2-doc-draft/PRD.md`、`S3-minutes/PRD.md`、"
        "`FINAL-REPORT.md` 里出现的 `eval-v1` / `det_*` 表述是 2026-11-27 当时的实现与基线记录，"
        "**按历史原样保留**；现行实现见 `validators.py` 的 docstring。\n"
    )
    if "历史文档口径" not in text:
        text = text.rstrip() + "\n" + note
        changes.append("README: 追加历史口径声明")
    path.write_text(text, encoding="utf-8")
    return changes


def main() -> int:
    for name, scenario in (
        ("S1", "S1 政策法规问答（无 RAG 版）"),
        ("S2", "S2 公文初稿"),
        ("S3", "S3 会议纪要"),
    ):
        print(patch_schema(name, scenario))
    for line in patch_readme():
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
