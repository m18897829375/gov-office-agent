#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 promptfoo 配置（臂 D）。

思路：把两套固定预测的每条记录变成一个 test case（provider=echo，prompt 回显 output），
再用 promptfoo 的**内置断言**做部分确定性校验：
- extraction / proofread：`is-json`
- proofread：对每处注入错误的正确写法加 `contains`（来自 data 的 edits）
- policy_qa：对每个 must_contain 组取首个词加 `contains`；对 must_not_contain 加 `not-contains`

这是"部分重实现"——不等于复用自研 grader，正是要量化的接入代价。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXP = HERE.parent
ROOT = EXP.parents[2]
EVAL = ROOT / "agent-eval-v1"
sys.path.insert(0, str(EVAL))

from common import SCENARIOS, load_scenario  # noqa: E402

DATA = EXP / "data"
PF = EXP / "pf"


def load_items() -> dict[str, dict]:
    out = {}
    for scenario in SCENARIOS:
        for item in load_scenario(scenario):
            out[item["id"]] = {**item, "scenario": scenario}
    return out


def yaml_quote(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def asserts_for(item: dict) -> list[str]:
    scenario = item["scenario"]
    lines: list[str] = []
    if scenario in ("extraction", "proofread"):
        lines.append("      - type: is-json")
    if scenario == "proofread":
        for edit in item.get("edits", []):
            right = edit.get("right")
            if right:
                lines.append(f"      - type: contains\n        value: {yaml_quote(right)}")
    if scenario == "policy_qa":
        for group in item.get("must_contain", []):
            if group:
                lines.append(f"      - type: contains\n        value: {yaml_quote(group[0])}")
        for banned in item.get("must_not_contain", []):
            lines.append(f"      - type: not-contains\n        value: {yaml_quote(banned)}")
    return lines


def main() -> int:
    PF.mkdir(exist_ok=True)
    items = load_items()
    head = [
        "# 由 arms/pf_build_config.py 生成，勿手改",
        "prompts:",
        '  - "{{output}}"',
        "providers:",
        "  - echo",
        "tests:",
    ]
    body: list[str] = []
    count = 0
    for name in ("perfect", "flawed"):
        rows = [json.loads(l) for l in (DATA / f"{name}.raw.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
        for rec in rows:
            item = items[rec["id"]]
            body.append(f"  - description: {yaml_quote(name + ':' + rec['id'])}")
            body.append("    vars:")
            body.append(f"      set: {yaml_quote(name)}")
            body.append(f"      rid: {yaml_quote(rec['id'])}")
            body.append(f"      scenario: {yaml_quote(item['scenario'])}")
            body.append(f"      output: {yaml_quote(rec.get('output', ''))}")
            asserts = asserts_for(item)
            if asserts:
                body.append("    assert:")
                body.extend(asserts)
            count += 1
    cfg = "\n".join(head + body) + "\n"
    (PF / "promptfooconfig.yaml").write_text(cfg, encoding="utf-8")
    print(f"tests={count} bytes={len(cfg)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
