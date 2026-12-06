#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自检：数据完整性 + 判分器区分度。

    python tests/test_selfcheck.py

它回答三个问题：
1. 题库本身有没有坏题（重复 id、注入错误不唯一、引用越界、时限格式错）。
2. 判分器会不会把“标准答案”判错（误杀）。
3. 判分器会不会把“刻意写坏”的答案放过（漏放）。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from common import KB, SCENARIOS, load_kb, load_scenario  # noqa: E402
from graders import GRADERS, apply_edits  # noqa: E402
from run_eval import Provider  # noqa: E402

PROBLEMS: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        PROBLEMS.append(message)


def section(title: str) -> None:
    print(f"\n== {title} ==")


def validate_data(kb: KB) -> None:
    counts = {name: len(load_scenario(name)) for name in SCENARIOS}
    print("题量：", counts)
    check(counts["policy_qa"] == 60, f"policy_qa 应为 60 题，实际 {counts['policy_qa']}")
    check(counts["proofread"] == 30, f"proofread 应为 30 题，实际 {counts['proofread']}")
    check(counts["extraction"] == 20, f"extraction 应为 20 题，实际 {counts['extraction']}")

    seen: set[str] = set()
    for name in SCENARIOS:
        for item in load_scenario(name):
            check(item["id"] not in seen, f"id 重复：{item['id']}")
            seen.add(item["id"])
            check(item.get("difficulty") in {"easy", "medium", "hard"}, f"{item['id']} difficulty 非法")
            check(item.get("risk") in {"low", "medium", "high"}, f"{item['id']} risk 非法")

    # policy_qa
    kinds = {"answerable": 0, "unanswerable": 0, "adversarial": 0}
    for item in load_scenario("policy_qa"):
        kinds[item["type"]] += 1
        for spec in item.get("must_cite", []):
            doc_id, _, art = spec.partition("#")
            check(doc_id in kb.docs, f"{item['id']} 引用不存在的 doc_id: {doc_id}")
            if art and doc_id in kb.docs:
                check(1 <= int(art) <= kb.n_articles(doc_id), f"{item['id']} 条款号越界: {spec}")
        for group in item.get("must_contain", []):
            check(isinstance(group, list) and group, f"{item['id']} must_contain 结构错误")
    print("policy_qa 构成：", kinds)
    check(kinds["answerable"] + kinds["unanswerable"] + kinds["adversarial"] == 60, "policy_qa 类型合计不为 60")
    check(kinds["unanswerable"] == 10, "无答案题应为 10 条")
    check(kinds["adversarial"] == 5, "对抗题应为 5 条")

    # proofread
    high_risk = 0
    for item in load_scenario("proofread"):
        if item["risk"] == "high":
            high_risk += 1
        broken = False
        for edit in item["edits"]:
            occurrences = item["original"].count(edit["wrong"])
            if occurrences != 1:
                broken = True
            check(occurrences == 1, f"{item['id']} 注入串出现 {occurrences} 次（必须唯一）：{edit['wrong']!r}")
            check(edit["wrong"] != edit["right"], f"{item['id']} 注入项为空操作：{edit['wrong']!r}")
            check(edit["type"] not in {"占位"}, f"{item['id']} 仍有占位错误")
        if not broken:
            gold = apply_edits(item["original"], item["edits"])
            check(gold != item["original"], f"{item['id']} 修改后与原文相同")
        check(len(item["edits"]) >= 5, f"{item['id']} 错误数少于 5")
    print(f"proofread 高风险题：{high_risk}")
    check(high_risk >= 10, "高风险审校题应不少于 10 条")

    # extraction
    empty_gold = 0
    for item in load_scenario("extraction"):
        gold = item["gold"]["action_items"]
        if not gold:
            empty_gold += 1
        for row in gold:
            check(set(row) == {"unit", "task", "deadline", "basis"}, f"{item['id']} gold 字段不齐")
            if row["deadline"] is not None:
                check(re.fullmatch(r"\d{4}-\d{2}-\d{2}", row["deadline"]) is not None,
                      f"{item['id']} deadline 格式错误：{row['deadline']}")
    print(f"extraction 空行动项题：{empty_gold}")
    check(empty_gold == 1, "应有 1 条“纯讨论、无行动项”的题")


def run_all(provider_name: str, kb: KB) -> dict[str, list[dict]]:
    provider = Provider(name=provider_name)
    results: dict[str, list[dict]] = {}
    for name in SCENARIOS:
        rows = []
        for item in load_scenario(name):
            item = {**item, "scenario": name}
            output, _ = provider.complete("", "", name, item, kb)
            rows.append(GRADERS[name](item, output, kb))
        results[name] = rows
    return results


def main() -> int:
    kb = load_kb()
    section("1. 题库完整性")
    validate_data(kb)

    section("2. 标准答案必须全过（防误杀）")
    perfect = run_all("mock:perfect", kb)
    for name, rows in perfect.items():
        passed = sum(1 for r in rows if r["pass"])
        print(f"{name}: {passed}/{len(rows)}")
        for row in rows:
            if not row["pass"]:
                print(f"  [误杀] {row['id']} score={row['score']} {row['reasons']}")
        check(passed == len(rows), f"{name} 存在误杀：{len(rows) - passed} 条")

    section("3. 故意写坏的答案必须被判失败（防漏放）")
    flawed = run_all("mock:flawed", kb)
    for name, rows in flawed.items():
        passed = sum(1 for r in rows if r["pass"])
        rate = passed / len(rows)
        print(f"{name}: 通过 {passed}/{len(rows)}（{rate:.0%}）")
        check(rate <= 0.2, f"{name} 对劣质输出过于宽容：{rate:.0%}")

    fabricated = sum(1 for r in flawed["policy_qa"] if r["flags"].get("fabricated_citation"))
    print(f"policy_qa 编造条款识别：{fabricated}/{len(flawed['policy_qa'])}")
    check(fabricated >= len(flawed["policy_qa"]) - 2, "编造条款识别率过低")

    missed = sum(1 for r in flawed["proofread"] if r["flags"].get("high_risk_missed"))
    print(f"proofread 高风险漏检识别：{missed} 条题")

    section("4. 过度改写必须被扣分")
    item = next(i for i in load_scenario("proofread") if i["id"] == "pf-001")
    item = {**item, "scenario": "proofread"}
    gold = apply_edits(item["original"], item["edits"])
    noisy = "补充说明：本通知同时适用于县直各单位及所属事业单位。" + gold
    row = GRADERS["proofread"](item, json.dumps({"corrected": noisy, "issues": []}, ensure_ascii=False), kb)
    print(f"over_edit={row['flags']['over_edit']} pass={row['pass']} checks={row['checks']}")
    check(row["flags"]["over_edit"] > 25, "过度改写未被统计")
    check(not row["pass"], "过度改写的答案不应通过")

    section("5. 否认式提及不应被判成幻觉")
    row = next(r for r in perfect["policy_qa"] if r["id"] == "pq-056")
    print(f"pq-056 pass={row['pass']} flags={row['flags']}")
    check(not row["flags"]["fabricated_citation"], "把“不存在第99条”误判成编造条款")

    print("\n" + "=" * 50)
    if PROBLEMS:
        print(f"自检失败：{len(PROBLEMS)} 项")
        for problem in PROBLEMS:
            print(" -", problem)
        return 1
    print("自检全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
