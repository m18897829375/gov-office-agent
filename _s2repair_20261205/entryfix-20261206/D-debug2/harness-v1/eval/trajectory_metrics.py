#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""轨迹级指标（确定性口径）。

来源：`harness-v1/05-评测与指标体系.md` §2.2、`04` §3.4（`TrajectoryRecord` 16 字段）。

设计原则：
1. **缺字段不得静默降级**：一条记录缺必填字段就计入 `invalid_records` 并在报告里点名，
   不能用默认值补齐后继续算（那会把数据质量问题藏起来）。
2. 全部指标确定性可算，不依赖模型 judge。
3. 口径写进代码注释，报告里同时输出 `metric_notes`，避免"同名指标不同算法"。

口径说明（与 M1 `gov_harness.metrics` 对齐，但输入是落盘轨迹而非内存计数器）：
- `steps_per_task`：每个 `task_id` 的记录条数（工具调用次数）的 mean / max。
- `tool_error_rate`：`error_kind != null` 的记录 / 总记录。
- `retry_rate`：**优先用可选字段 `attempt`**（`attempt > 1` 的记录数 / 总记录，**精确口径**）；
  旧记录没有该字段时回退到代理口径（同任务内、与上一条 `(tool, args_digest)` 相同），并在
  `metric_sources.retry = "proxy_prev_digest"` 与 `proxy = true` 里标明。
- `duplicate_side_effects`：**优先用可选字段 `side_effect`**（`write|external` 才计入副作用），
  按 `(task_id, tool, args_digest)` 分组，组内 `dedup_hit=false` 且 `verdict != "deny"` 的记录 > 1 计一次重复；
  旧记录没有该字段时回退到外部声明：传 `--write-tools` → 仅集合内工具；不传 → 保守统计全部工具。
  来源写入 `duplicate_scope` / `metric_sources.side_effect`。
- `verify_failures`：轨迹侧代理 = `error_kind == "needs_human"`；
  若提供 `--audit`，以审计 `kind == "verify.failed"` 的精确计数为准，并在输出里标注来源。
- `tool_sequence_fingerprint`：每个任务按 `step` 排序后拼接工具名，再对全部任务序列做 sha256；
  用于判断"两次运行的路径是否一致"，不做质量判断。

三个来源字段（`side_effect` / `attempt`）是 2026-11-24（T18，E148）新增的**可选**字段，
目的就是消除下面的代理口径；旧记录仍可算，只是报告会标 `proxy=true`。
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Iterable

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src"
if str(SRC) not in sys.path:  # 允许独立 CLI 运行
    sys.path.insert(0, str(SRC))

from gov_harness.models import M1_TRAJECTORY_FIELDS  # noqa: E402

METRIC_NOTES = {
    "steps_per_task": "每个 task 的 TrajectoryRecord 条数（= 工具调用次数）",
    "tool_error_rate": "error_kind != null 的记录 / 总记录",
    "retry_rate": "优先 attempt>1 记录占比（精确）；无该字段时为『同任务内与上一条 (tool, args_digest) 相同』的代理口径",
    "duplicate_side_effects": "优先 side_effect∈{write,external}（精确）；无该字段时按 write_tools 声明，未声明则保守统计全部工具",
    "verify_failures": "轨迹代理 = error_kind == needs_human；有审计时以 audit 的 verify.failed 为准",
    "tool_sequence_fingerprint": "按 task 排序拼接工具名后的 sha256（路径一致性，不做质量判断）",
}

VERIFY_ERROR_KIND = "needs_human"
SIDE_EFFECT_VALUES = frozenset({"none", "write", "external"})
SIDE_EFFECT_WRITES = frozenset({"write", "external"})


class TrajectoryMetricsError(RuntimeError):
    """输入不可用（文件缺失/整体不是 NDJSON）时抛出，由调用方 fail-closed。"""


def _require_fields(record: dict[str, Any]) -> list[str]:
    return [key for key in M1_TRAJECTORY_FIELDS if key not in record]


def load_records(path: str | Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    """读取 NDJSON。

    Returns: (valid_records, invalid_records, total_lines)
    `invalid_records` 每项含 `line` / `reason`，由报告点名。
    """
    p = Path(path)
    if not p.is_file():
        raise TrajectoryMetricsError(f"trajectory file not found: {p}")
    valid: list[dict[str, Any]] = []
    invalid: list[dict[str, Any]] = []
    total = 0
    for lineno, raw in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip():
            continue
        total += 1
        try:
            record = json.loads(raw)
        except json.JSONDecodeError as exc:
            invalid.append({"line": lineno, "reason": f"invalid_json: {exc}"})
            continue
        if not isinstance(record, dict):
            invalid.append({"line": lineno, "reason": "record_not_object"})
            continue
        missing = _require_fields(record)
        if missing:
            invalid.append({"line": lineno, "reason": f"missing_fields: {missing}"})
            continue
        # 可选字段只在存在时校验；非法取值计入 invalid（不静默丢字段）。
        if "side_effect" in record and record["side_effect"] not in SIDE_EFFECT_VALUES:
            invalid.append({"line": lineno, "reason": f"invalid_side_effect: {record['side_effect']!r}"})
            continue
        if "attempt" in record:
            attempt = record["attempt"]
            if not isinstance(attempt, int) or isinstance(attempt, bool) or attempt < 0:
                invalid.append({"line": lineno, "reason": f"invalid_attempt: {attempt!r}"})
                continue
        valid.append(record)
    return valid, invalid, total


def verify_failures_from_audit(path: str | Path) -> int:
    """从 M1 审计 JSONL 精确统计 `verify.failed`。"""
    p = Path(path)
    if not p.is_file():
        raise TrajectoryMetricsError(f"audit file not found: {p}")
    count = 0
    for raw in p.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        try:
            event = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get("kind") == "verify.failed":
            count += 1
    return count


def _task_sequences(records: Iterable[dict[str, Any]]) -> dict[str, list[str]]:
    by_task: dict[str, list[tuple[int, str]]] = {}
    for row in records:
        by_task.setdefault(str(row["task_id"]), []).append((int(row["step"]), str(row["tool"])))
    return {task: [tool for _, tool in sorted(steps)] for task, steps in by_task.items()}


def sequence_fingerprint(records: Iterable[dict[str, Any]]) -> str:
    rows = list(records)
    if not rows:
        return "n/a"
    seqs = _task_sequences(rows)
    payload = json.dumps({task: seqs[task] for task in sorted(seqs)}, ensure_ascii=False)
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def compute(
    records: list[dict[str, Any]],
    *,
    invalid: list[dict[str, Any]] | None = None,
    audit_path: str | Path | None = None,
    write_tools: set[str] | None = None,
) -> dict[str, Any]:
    """计算 6 项轨迹指标。

    `write_tools`：声明"哪些工具会产生副作用"（来自工具注册表 / 平台 `tools.yaml`）。
    - 传入 → 重复副作用只在集合内的工具上统计（精确口径）；
    - 不传 → **保守口径：所有工具都算**（gate 默认 fail-closed，宁可多报不可漏报）。
    轨迹记录本身没有 `side_effect` 字段（16 字段契约不含），所以必须由外部声明，不能猜。
    """
    invalid = invalid or []
    total = len(records)
    per_task: dict[str, int] = {}
    errors = 0
    retries = 0
    dedup_hits = 0
    group_exec: dict[tuple[str, str, str], int] = {}
    prev: dict[str, tuple[str, str]] = {}
    has_side_effect = any("side_effect" in row for row in records)
    has_attempt = any("attempt" in row for row in records)

    for row in records:
        task = str(row["task_id"])
        tool = str(row["tool"])
        digest = str(row["args_digest"])
        per_task[task] = per_task.get(task, 0) + 1
        if row.get("error_kind"):
            errors += 1
        if row.get("dedup_hit"):
            dedup_hits += 1
        # retry：有 attempt 字段就精确算，否则沿用"同任务内与上一条 (tool, args_digest) 相同"的代理
        if "attempt" in row:
            try:
                attempt = int(row.get("attempt") or 1)
            except (TypeError, ValueError):
                attempt = 1
            if attempt > 1:
                retries += 1
        elif prev.get(task) == (tool, digest):
            retries += 1
        prev[task] = (tool, digest)
        # duplicate：有 side_effect 字段就只看 write/external；否则按声明/保守口径
        if "side_effect" in row:
            eligible = str(row["side_effect"]) in SIDE_EFFECT_WRITES
        else:
            eligible = write_tools is None or tool in write_tools
        if eligible and not row.get("dedup_hit") and row.get("verdict") != "deny":
            key = (task, tool, digest)
            group_exec[key] = group_exec.get(key, 0) + 1

    duplicates = sum(1 for count in group_exec.values() if count > 1)
    verify_failures = 0
    verify_source = "trajectory_proxy:error_kind=needs_human"
    if audit_path is not None:
        verify_failures = verify_failures_from_audit(audit_path)
        verify_source = f"audit:{Path(audit_path).name}"
    else:
        verify_failures = sum(1 for row in records if row.get("error_kind") == VERIFY_ERROR_KIND)

    steps = list(per_task.values())
    if has_side_effect:
        duplicate_scope = "side_effect_field"
    elif write_tools is None:
        duplicate_scope = "all_tools（保守口径）"
    else:
        duplicate_scope = f"write_tools:{len(write_tools)}"
    metric_sources = {
        "side_effect": "field" if has_side_effect else ("write_tools" if write_tools is not None else "conservative_all"),
        "retry": "field_attempt" if has_attempt else "proxy_prev_digest",
        "verify": verify_source,
    }
    return {
        "records": total,
        "total_lines": total + len(invalid),
        "invalid_records": len(invalid),
        "invalid_samples": invalid[:5],
        "tasks": len(per_task),
        "steps_per_task": {
            "mean": round(sum(steps) / len(steps), 4) if steps else 0.0,
            "max": max(steps) if steps else 0,
            "per_task": dict(sorted(per_task.items())),
        },
        "tool_error_rate": round(errors / total, 6) if total else 0.0,
        "retry_rate": round(retries / total, 6) if total else 0.0,
        "duplicate_side_effects": duplicates,
        "duplicate_scope": duplicate_scope,
        "dedup_hits": dedup_hits,
        "verify_failures": verify_failures,
        "verify_failures_source": verify_source,
        "tool_sequence_fingerprint": sequence_fingerprint(records),
        "metric_sources": metric_sources,
        "proxy": (not has_side_effect) or (not has_attempt),
        "metric_notes": METRIC_NOTES,
    }


def compute_from_path(
    path: str | Path,
    *,
    audit_path: str | Path | None = None,
    write_tools: set[str] | None = None,
) -> dict[str, Any]:
    records, invalid, _ = load_records(path)
    return compute(records, invalid=invalid, audit_path=audit_path, write_tools=write_tools)


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="轨迹级指标（确定性）")
    ap.add_argument("--trajectories", required=True, help="TrajectoryRecord NDJSON")
    ap.add_argument("--audit", default="", help="可选：M1 审计 JSONL（精确统计 verify.failed）")
    ap.add_argument(
        "--write-tools",
        default="",
        help="可选：逗号分隔的副作用工具名（精确口径）；不传则保守统计全部工具",
    )
    ap.add_argument("--out", default="", help="可选：结果 JSON 输出路径")
    args = ap.parse_args(argv)

    write_tools = {t.strip() for t in args.write_tools.split(",") if t.strip()} or None
    try:
        payload = compute_from_path(
            args.trajectories, audit_path=args.audit or None, write_tools=write_tools
        )
    except TrajectoryMetricsError as exc:
        print(f"[trajectory] ERROR {exc}", file=sys.stderr)
        return 2
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
        print(f"[trajectory] wrote {args.out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
