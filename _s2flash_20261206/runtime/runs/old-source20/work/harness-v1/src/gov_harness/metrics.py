"""轨迹指标（N/M 子系统的确定性口径）。

口径来源：`harness-v1/05-评测与指标体系.md` §2.2。
全部指标确定性可算，不依赖模型 judge。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from .models import ErrorKind, Verdict


def _p95(values: Iterable[float]) -> float:
    data = sorted(values)
    if not data:
        return 0.0
    idx = max(0, min(len(data) - 1, int(round(0.95 * (len(data) - 1)))))
    return float(data[idx])


@dataclass
class Metrics:
    total_calls: int = 0
    failed_calls: int = 0
    retries: int = 0
    verify_failures: int = 0
    write_calls: int = 0
    approvals: int = 0
    dedup_hits: int = 0
    calls_per_task: dict[str, int] = field(default_factory=dict)
    executions_per_key: dict[str, int] = field(default_factory=dict)
    approval_latencies_ms: list[float] = field(default_factory=list)

    # -- 记录 ----------------------------------------------------------
    def record_call(
        self,
        *,
        task_id: str,
        tool: str,
        verdict: Verdict,
        is_write: bool,
        error_kind: ErrorKind | None,
        dedup_hit: bool,
    ) -> None:
        self.total_calls += 1
        self.calls_per_task[task_id] = self.calls_per_task.get(task_id, 0) + 1
        if error_kind is not None:
            self.failed_calls += 1
        if is_write:
            self.write_calls += 1
        if dedup_hit:
            self.dedup_hits += 1

    def record_retry(self) -> None:
        self.retries += 1

    def record_verify_failure(self) -> None:
        self.verify_failures += 1

    def record_approval(self, latency_ms: float) -> None:
        self.approvals += 1
        self.approval_latencies_ms.append(float(latency_ms))

    def record_execution(self, idempotency_key: str) -> None:
        self.executions_per_key[idempotency_key] = (
            self.executions_per_key.get(idempotency_key, 0) + 1
        )

    # -- 汇总 ----------------------------------------------------------
    @property
    def duplicate_side_effects(self) -> int:
        return sum(max(0, n - 1) for n in self.executions_per_key.values())

    def snapshot(self) -> dict[str, Any]:
        steps = list(self.calls_per_task.values())
        return {
            "total_calls": self.total_calls,
            "steps_per_task": {
                "tasks": len(steps),
                "mean": (sum(steps) / len(steps)) if steps else 0.0,
                "max": max(steps) if steps else 0,
                "per_task": dict(self.calls_per_task),
            },
            "tool_error_rate": (self.failed_calls / self.total_calls) if self.total_calls else 0.0,
            "retry_rate": (self.retries / self.total_calls) if self.total_calls else 0.0,
            "duplicate_side_effects": self.duplicate_side_effects,
            "verify_failures": self.verify_failures,
            "verify_failure_rate": (
                self.verify_failures / self.write_calls if self.write_calls else 0.0
            ),
            "approval_count": self.approvals,
            "approval_latency_p95_ms": _p95(self.approval_latencies_ms),
            "dedup_hits": self.dedup_hits,
        }


def compute_from_trajectory(records: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """从轨迹记录纯函数计算（用于离线复盘；与运行时 Metrics 口径一致）。"""
    rows = list(records)
    total = len(rows)
    errors = sum(1 for row in rows if row.get("error_kind"))
    per_task: dict[str, int] = {}
    for row in rows:
        task_id = str(row["task_id"])
        per_task[task_id] = per_task.get(task_id, 0) + 1
    write_calls = sum(1 for row in rows if row.get("verdict") == Verdict.REQUIRE_APPROVAL.value)
    return {
        "total_calls": total,
        "tool_error_rate": (errors / total) if total else 0.0,
        "steps_per_task_mean": (sum(per_task.values()) / len(per_task)) if per_task else 0.0,
        "dedup_hits": sum(1 for row in rows if row.get("dedup_hit")),
        "approval_required": write_calls,
    }
