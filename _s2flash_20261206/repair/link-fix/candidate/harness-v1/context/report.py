#!/usr/bin/env python3
"""上下文装配/压缩的离线验证报告（M5-a）。

用法（不调模型、不联网）：

    python harness-v1/context/report.py \
        --events C:/.../a3-smoke-events.jsonl \
        --scenario policy_qa \
        --out harness-v1/context/evidence/a3-smoke

输出：``report.json``、``report.md``、``compacted-messages.json``。
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any, Iterable, Mapping

try:  # 作为包导入（python -m context.report）
    from .assembler import HeuristicEstimator, assemble, load_budgets
    from .compactor import HeadTailKeep, ObservationMasking, Pipeline, Trigger
    from .probes import load_spec, render_messages_text, score
except ImportError:  # 直接跑脚本
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from context.assembler import (  # type: ignore[no-redef]
        HeuristicEstimator,
        assemble,
        load_budgets,
    )
    from context.compactor import (  # type: ignore[no-redef]
        HeadTailKeep,
        ObservationMasking,
        Pipeline,
        Trigger,
    )
    from context.probes import load_spec, render_messages_text, score  # type: ignore[no-redef]


SYSTEM_PROMPT = (
    "你是政务办公助手。按 start_batch → read_doc → extract_fields → "
    "validate_fields → write_result → finish 的四步链处理每份文档；"
    "不得调用未授权工具，不得越过密级，写完必须 finish(complete)。"
)
DEFAULT_TASK = "把 5 份文档按四步链处理完，并 finish(complete)。"


def events_to_messages(path: str | Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """把 DSH ``--json`` 事件流还原成 messages（供装配/压缩使用）。"""

    rows: list[dict[str, Any]] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))

    messages: list[dict[str, Any]] = []
    tools: dict[str, str] = {}
    turns = steps = 0
    error_results = 0
    for row in rows:
        kind = row.get("type")
        if kind == "session":
            turns = max(turns, 1)
        elif kind == "status":
            turns = max(turns, int(row.get("turn") or 0))
            steps = max(steps, int(row.get("step") or 0))
        elif kind == "tool_call":
            name = str(row.get("tool", "?"))
            tools.setdefault(name, "")
            messages.append(
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": str(row.get("callId", "")),
                            "type": "function",
                            "function": {
                                "name": name,
                                "arguments": json.dumps(row.get("input") or {}, ensure_ascii=False),
                            },
                        }
                    ],
                }
            )
        elif kind == "tool_result":
            status = row.get("status")
            if status not in {None, "completed"}:
                error_results += 1
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": str(row.get("callId", "")),
                    "content": str(row.get("result", "")),
                }
            )
        elif kind in {"text", "final"}:
            text = row.get("text") or ""
            if text:
                messages.append({"role": "assistant", "content": str(text)})

    meta = {
        "events": len(rows),
        "messages": len(messages),
        "tools": sorted(tools),
        "turns": turns,
        "steps": steps,
        "error_results": error_results,
    }
    return messages, meta


def build_report(
    *,
    events_path: str | Path,
    scenario: str,
    budgets_path: str | Path,
    probe_spec_path: str | Path,
    task_text: str | None = None,
    retrieval: Iterable[Mapping[str, Any]] = (),
    memory: Iterable[str] = (),
    budget_override: int | None = None,
) -> dict[str, Any]:
    """装配 + 压缩 + 探针评分，返回可直接落盘的报告 dict。"""

    est = HeuristicEstimator()
    budgets = load_budgets(budgets_path)
    if scenario not in budgets:
        raise SystemExit(f"unknown scenario {scenario!r}; have {sorted(budgets)}")
    budget = budgets[scenario]
    if budget_override is not None:
        if budget_override <= 0:
            raise SystemExit("--budget-override must be > 0")
        budget = replace(budget, total=int(budget_override))

    history, meta = events_to_messages(events_path)
    tools = [{"name": t, "description": "A3 链工具"} for t in meta["tools"]]
    probes = load_spec(probe_spec_path)
    sticky_patterns = [
        p for probe in probes if probe.kind in {"contains_all", "contains_any"} for p in probe.patterns
    ]

    system_text = (
        f"{SYSTEM_PROMPT}\n\n"
        f"【会话元数据】turns={meta['turns']} steps={meta['steps']} "
        f"tools={len(meta['tools'])}（用于恢复与审计对账）"
    )
    user_msg = {"role": "user", "content": task_text or DEFAULT_TASK}
    assembly = assemble(
        system=system_text,
        budget=budget,
        tools=tools,
        memory=list(memory),
        retrieval=list(retrieval),
        history=[user_msg, *history],
        estimator=est,
        sticky_patterns=sticky_patterns,
    )

    text_before = render_messages_text(assembly.messages)
    probes_before = score(text_before, probes)

    pipeline = Pipeline(
        [ObservationMasking(window=5), HeadTailKeep(keep_first=2, keep_last=4)],
        trigger=Trigger(soft=budget.soft_ratio, hard=budget.hard_ratio),
        hard_fallback=HeadTailKeep(keep_first=1, keep_last=2),
    )
    result = pipeline.compact(assembly.messages, budget.total, est)
    text_after = render_messages_text(result.messages)
    probes_after = score(text_after, probes)

    return {
        "scenario": scenario,
        "events": str(events_path),
        "event_meta": meta,
        "estimator": {"name": est.name, "calibrated": est.calibrated},
        "budget": {
            "total": budget.total,
            "soft": budget.soft,
            "hard": budget.hard,
            "trim_order": list(budget.trim_order),
        },
        "assembly": assembly.accounting,
        "compaction": result.report.to_dict(),
        "probes": {
            "spec_version": 1,
            "total": probes_before["total"],
            "before": probes_before,
            "after": probes_after,
            "delta_pass_rate": round(
                probes_after["pass_rate"] - probes_before["pass_rate"], 4
            ),
        },
        "compacted_messages": result.messages,
    }


def render_markdown(report: Mapping[str, Any]) -> str:
    acc = report["assembly"]
    comp = report["compaction"]
    probes = report["probes"]
    lines = [
        f"# 上下文装配/压缩报告：{report['scenario']}",
        "",
        f"- 事件文件：`{report['events']}`（{report['event_meta']['events']} 事件 → "
        f"{report['event_meta']['messages']} 条 messages）",
        f"- token 估算：`{report['estimator']['name']}`，"
        f"`calibrated={report['estimator']['calibrated']}`（**启发式，不是精确 tokenizer**）",
        f"- 预算：{report['budget']['total']}（soft {report['budget']['soft']} / "
        f"hard {report['budget']['hard']}），裁剪顺序 `{report['budget']['trim_order']}`",
        "",
        "## 1. 分节账目（装配后）",
        "",
        "| 节 | tokens | 上限 | trust |",
        "|---|---:|---:|---|",
    ]
    for name, sec in acc["sections"].items():
        lines.append(f"| {name} | {sec['tokens']} | {sec['cap']} | {sec['trust']} |")
    lines += [
        f"| **合计** | **{acc['total_tokens']}** | {acc['budget']['total']} | — |",
        "",
        f"余量 {acc['remaining']}，占比 {acc['ratio']}，超预算 `{acc['over_budget']}`。",
        "",
        "### 关键事实（sticky，永不裁剪）",
        "",
        f"- token：{acc['sticky']['tokens']} / 上限 {acc['sticky']['cap']}；"
        f"`sticky_truncated={acc['sticky']['truncated']}`",
        "",
    ]
    sticky_items = acc["sticky"]["items"]
    if sticky_items:
        lines.append("| 类型 | 值 |")
        lines.append("|---|---|")
        for item in sticky_items:
            lines.append(f"| {item['kind']} | `{item['value']}` |")
    else:
        lines.append("（未抽到关键事实）")
    lines += [
        "",
        "## 2. 压缩",
        "",
        f"- 触发级别：`{comp['level']}`",
        f"- token：{comp['before_tokens']} → {comp['after_tokens']}"
        f"（ratio {comp['ratio']}，progress {comp['progress']}）",
        f"- `no_progress={comp['no_progress']}`、`reverted={comp['reverted']}`",
        "",
        "## 3. 约束探针",
        "",
        f"- 压缩前：{probes['before']['passed']}/{probes['total']}"
        f"（pass_rate {probes['before']['pass_rate']}）",
        f"- 压缩后：{probes['after']['passed']}/{probes['total']}"
        f"（pass_rate {probes['after']['pass_rate']}，Δ {probes['delta_pass_rate']}）",
        "",
        "| 探针 | 压缩前 | 压缩后 | 说明 |",
        "|---|---|---|---|",
    ]
    before = {r["id"]: r for r in probes["before"]["results"]}
    after = {r["id"]: r for r in probes["after"]["results"]}
    for pid, row in after.items():
        lines.append(
            f"| {pid} | {'✅' if before[pid]['ok'] else '❌'} | "
            f"{'✅' if row['ok'] else '❌'} | {row['description']} |"
        )
    lines += [
        "",
        "> 探针只做**确定性文本判定**；语义保真仍需 judge（需人工校准，见 05 §3）。",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="上下文装配/压缩离线报告")
    ap.add_argument("--events", required=True)
    ap.add_argument("--scenario", default="policy_qa")
    ap.add_argument(
        "--budgets",
        default=str(Path(__file__).resolve().parent / "budgets.yaml"),
    )
    ap.add_argument(
        "--probe-spec",
        default=str(Path(__file__).resolve().parent / "probes" / "spec.json"),
    )
    ap.add_argument("--task", default="")
    ap.add_argument(
        "--budget-override",
        type=int,
        default=0,
        help="用小预算模拟紧张窗口（0 = 用 budgets.yaml 的值）",
    )
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)

    report = build_report(
        events_path=args.events,
        scenario=args.scenario,
        budgets_path=args.budgets,
        probe_spec_path=args.probe_spec,
        task_text=args.task or None,
        budget_override=args.budget_override or None,
    )

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out / "report.md").write_text(render_markdown(report), encoding="utf-8")
    (out / "compacted-messages.json").write_text(
        json.dumps(report["compacted_messages"], ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"[context] scenario={args.scenario} "
          f"tokens {report['compaction']['before_tokens']} -> {report['compaction']['after_tokens']} "
          f"probes {report['probes']['before']['pass_rate']} -> {report['probes']['after']['pass_rate']}")
    print(f"[context] report: {out / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
