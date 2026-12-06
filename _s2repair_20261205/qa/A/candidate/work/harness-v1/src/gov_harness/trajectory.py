"""轨迹（O 子系统入口）：NDJSON 落盘 + 摘要校验。

统一由本模块产出 07 §1 的 `TrajectoryRecord`；M1 必填 16 字段，
O 阶段的 5 个必填扩展（traj_id / kind / clearance / tenant_id / trace_id）以默认值带出。

2026-11-24（T18，依据 E148）：新增两个**可选**字段 `side_effect`（none|write|external）
与 `attempt`（int ≥ 0）。旧记录缺这两个字段仍合法；`read_trajectory` 只在字段**存在时**校验取值。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from .models import M1_TRAJECTORY_FIELDS, M1_TRAJECTORY_OPTIONAL_FIELDS, TrajectoryRecord

SIDE_EFFECT_VALUES = frozenset({"none", "write", "external"})


class TrajectoryError(RuntimeError):
    pass


class TrajectoryWriter:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, record: TrajectoryRecord) -> dict[str, Any]:
        missing = record.missing_required()
        if missing:
            raise TrajectoryError(f"trajectory record missing required fields: {missing}")
        data = record.to_dict()
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(data, ensure_ascii=False, sort_keys=True) + "\n")
            fh.flush()
        return data

    def read_all(self, task_id: str | None = None) -> list[dict[str, Any]]:
        return read_trajectory(self.path, task_id=task_id)

    def count(self) -> int:
        if not self.path.is_file():
            return 0
        return sum(1 for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip())


def read_trajectory(path: str | Path, task_id: str | None = None) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.is_file():
        return []
    out: list[dict[str, Any]] = []
    for raw in p.read_text(encoding="utf-8").splitlines():
        if not raw.strip():
            continue
        record = json.loads(raw)
        if task_id is not None and record.get("task_id") != task_id:
            continue
        missing = [key for key in M1_TRAJECTORY_FIELDS if key not in record]
        if missing:
            raise TrajectoryError(f"trajectory record missing {missing}: {record.get('traj_id')}")
        # 可选字段只在存在时校验；不合法要显式报错，不静默忽略。
        if "side_effect" in record and record["side_effect"] not in SIDE_EFFECT_VALUES:
            raise TrajectoryError(
                f"trajectory record has invalid side_effect {record['side_effect']!r}: "
                f"{record.get('traj_id')}"
            )
        if "attempt" in record:
            attempt = record["attempt"]
            if not isinstance(attempt, int) or isinstance(attempt, bool) or attempt < 0:
                raise TrajectoryError(
                    f"trajectory record has invalid attempt {attempt!r}: {record.get('traj_id')}"
                )
        out.append(record)
    return out


def required_fields() -> tuple[str, ...]:
    return M1_TRAJECTORY_FIELDS


def summarize(records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    rows = list(records)
    return {
        "records": len(rows),
        "tasks": len({row["task_id"] for row in rows}),
        "denied": sum(1 for row in rows if row["verdict"] == "deny"),
        "dedup_hits": sum(1 for row in rows if row["dedup_hit"]),
        "errors": sum(1 for row in rows if row.get("error_kind")),
    }
