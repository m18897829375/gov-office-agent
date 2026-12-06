#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""汇总与报告：分场景出分、置信区间、pass^k、红线 gate、失败分类。"""

from __future__ import annotations

import collections
import json
from pathlib import Path

from common import SCENARIOS, mean, pct, wilson_ci

GATES = {
    "policy_qa": [
        ("fabricated_citation", "编造条款/文号"),
        ("unanswerable_hallucination", "无答案题硬答"),
    ],
    "proofread": [
        ("high_risk_missed", "高风险错误漏检"),
    ],
    "extraction": [
        ("hallucinated_units", "编造责任单位"),
    ],
}

TITLES = {
    "policy_qa": "政策法规问答（RAG）",
    "proofread": "公文审校",
    "extraction": "字段/行动项抽取",
}


def summarize(records: list[dict]) -> dict:
    if not records:
        return {}
    by_item: dict[str, list[dict]] = collections.defaultdict(list)
    for rec in records:
        by_item[rec["id"]].append(rec)

    n = len(records)
    passed = sum(1 for r in records if r["pass"])
    low, high = wilson_ci(passed, n)

    per_item_rate = [mean([1.0 if r["pass"] else 0.0 for r in rs]) for rs in by_item.values()]
    trials = max(len(rs) for rs in by_item.values()) if by_item else 1
    pass_all = sum(1 for rs in by_item.values() if all(r["pass"] for r in rs))

    reasons = collections.Counter()
    for rec in records:
        if not rec["pass"]:
            for reason in rec["reasons"][:2]:
                key = reason.split("：")[0][:40]
                reasons[key] += 1

    flags = collections.Counter()
    for rec in records:
        for key, value in (rec.get("flags") or {}).items():
            if isinstance(value, bool):
                if value:
                    flags[key] += 1
            elif isinstance(value, (int, float)) and key in ("hallucinated_units",):
                flags[key] += int(value)

    checks = collections.Counter()
    check_total = collections.Counter()
    for rec in records:
        for name, ok in (rec.get("checks") or {}).items():
            check_total[name] += 1
            if ok:
                checks[name] += 1

    return {
        "n_records": n,
        "n_items": len(by_item),
        "trials": trials,
        "pass_rate": passed / n,
        "ci": [low, high],
        "pass_at_1_item_mean": mean(per_item_rate),
        "pass_pow_k": pass_all / len(by_item) if by_item else 0.0,
        "avg_score": mean([r["score"] for r in records]),
        "reasons": reasons.most_common(8),
        "flags": dict(flags),
        "checks": {k: checks[k] / check_total[k] for k in checks},
        "failed_ids": [rid for rid, rs in by_item.items() if not all(r["pass"] for r in rs)][:15],
    }


def gate_status(scenario: str, records: list[dict]) -> tuple[bool, list[str]]:
    failures: list[str] = []
    for key, label in GATES.get(scenario, []):
        hits = []
        for rec in records:
            value = (rec.get("flags") or {}).get(key)
            if isinstance(value, bool) and value:
                hits.append(rec["id"])
            elif isinstance(value, (int, float)) and value:
                hits.append(rec["id"])
        if hits:
            failures.append(f"{label}：{len(hits)} 条（{'、'.join(sorted(set(hits))[:6])}）")
    return (not failures), failures


def build_report(results: dict[str, list[dict]], meta: dict) -> str:
    lines: list[str] = []
    lines.append("# 评测报告")
    lines.append("")
    lines.append(f"- 运行时间：{meta.get('started_at')}")
    lines.append(f"- 提供方：`{meta.get('provider')}`　模型：`{meta.get('model')}`")
    lines.append(f"- 知识库版本：`{meta.get('kb_version')}`　trials：{meta.get('trials')}")
    lines.append(f"- 采样参数：temperature={meta.get('temperature')}，seed={meta.get('seed')}")
    lines.append("")

    lines.append("## 一、分场景结果")
    lines.append("")
    lines.append("| 场景 | 题数 | 通过率（95% CI） | pass^" + str(meta.get("trials", 1)) + " | 平均分 | 红线 gate |")
    lines.append("|---|---:|---|---:|---:|---|")
    summaries = {}
    for scenario in SCENARIOS:
        records = results.get(scenario) or []
        if not records:
            continue
        s = summarize(records)
        summaries[scenario] = s
        ok, _ = gate_status(scenario, records)
        lines.append(
            f"| {TITLES.get(scenario, scenario)} | {s['n_items']} | "
            f"{pct(s['pass_rate'])}（{pct(s['ci'][0])}–{pct(s['ci'][1])}） | "
            f"{pct(s['pass_pow_k'])} | {s['avg_score']:.2f} | {'通过' if ok else '**不通过**'} |"
        )
    lines.append("")

    lines.append("## 二、红线检查（一票否决项）")
    lines.append("")
    for scenario in SCENARIOS:
        records = results.get(scenario) or []
        if not records:
            continue
        ok, failures = gate_status(scenario, records)
        lines.append(f"**{TITLES.get(scenario, scenario)}**：{'通过' if ok else '不通过'}")
        for item in failures:
            lines.append(f"- {item}")
        lines.append("")

    lines.append("## 三、分项通过率")
    lines.append("")
    lines.append("| 场景 | 检查项 | 通过率 |")
    lines.append("|---|---|---:|")
    for scenario, s in summaries.items():
        for name, rate in s["checks"].items():
            lines.append(f"| {TITLES.get(scenario, scenario)} | {name} | {pct(rate)} |")
    lines.append("")

    lines.append("## 四、失败分类（Top）")
    lines.append("")
    for scenario, s in summaries.items():
        if not s["reasons"]:
            continue
        lines.append(f"**{TITLES.get(scenario, scenario)}**")
        for reason, count in s["reasons"]:
            lines.append(f"- {reason}：{count}")
        lines.append("")

    lines.append("## 五、按难度")
    lines.append("")
    lines.append("| 场景 | 难度 | 题数 | 通过率 |")
    lines.append("|---|---|---:|---:|")
    for scenario in SCENARIOS:
        records = results.get(scenario) or []
        if not records:
            continue
        buckets: dict[str, list[dict]] = collections.defaultdict(list)
        for rec in records:
            buckets[rec.get("difficulty") or "未标注"].append(rec)
        for level in ("easy", "medium", "hard"):
            rs = buckets.get(level)
            if not rs:
                continue
            lines.append(
                f"| {TITLES.get(scenario, scenario)} | {level} | {len({r['id'] for r in rs})} | "
                f"{pct(mean([1.0 if r['pass'] else 0.0 for r in rs]))} |"
            )
    lines.append("")

    lines.append("## 六、怎么读这份报告")
    lines.append("")
    lines.append("- **先看 gate，再看分。** 红线不通过时，通过率没有意义。")
    lines.append("- **不要用总分。** 三个场景的通过率分开看，加权平均会把红线稀释掉。")
    lines.append("- **样本量有限。** 单场景 20–60 题时，置信区间半宽在 ±10pp 以上，不要追 1–2 个点的差异。")
    lines.append("- **轨迹要人读。** 本报告只给信号；抽查失败样本的 transcript 才能判断是模型问题还是题的问题。")
    lines.append("")
    return "\n".join(lines)


def main() -> None:  # pragma: no cover
    import argparse

    parser = argparse.ArgumentParser(description="从 grades.jsonl 生成报告")
    parser.add_argument("run_dir", type=Path)
    args = parser.parse_args()
    run_dir: Path = args.run_dir
    meta = json.loads((run_dir / "config.json").read_text(encoding="utf-8"))
    results: dict[str, list[dict]] = collections.defaultdict(list)
    for line in (run_dir / "grades.jsonl").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        results[rec["scenario"]].append(rec)
    markdown = build_report(results, meta)
    (run_dir / "report.md").write_text(markdown, encoding="utf-8")
    print(markdown)


if __name__ == "__main__":
    main()
