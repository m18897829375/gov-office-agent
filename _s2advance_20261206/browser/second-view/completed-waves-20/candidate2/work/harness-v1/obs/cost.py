#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""成本归因与预算熔断（T31 = T-20 剩余缺口）。

设计约束（与 04/07 契约一致，不新增依赖）：

1. **不猜**：`TrajectoryRecord` 只有 `tokens`（总数），没有 in/out 拆分。
   因此成本折算默认按 **output 单价** 计（`token_split="output_only"`），
   并在报告里显式标注；模型不在注册表里时 `cost_unknown=true`、成本记 0。
2. **可恢复**：预算账本落 SQLite（WAL），进程重启后 `snapshot/check` 结果不变。
3. **可解释**：`check()` 返回 `status=allow|warn|block` 与 `reasons[]`，
   API 只据此决定 429 与响应头，不自己算阈值。
4. **缺省不限制**：没有预算配置时 `check()` 一律 `allow / limited=false`，
   避免给既有调用方带来行为变化（M6-b 的 12 个端点语义不变）。
"""

from __future__ import annotations

import math
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

try:  # PyYAML 是本机既有依赖；缺失时 fail-closed 而不是静默
    import yaml
except Exception as exc:  # pragma: no cover - 环境缺依赖时才会触发
    raise RuntimeError("obs.cost 需要 PyYAML") from exc


# ---------------------------------------------------------------------------
# 模型单价
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ModelCost:
    model_id: str
    cost_per_1k_in: float
    cost_per_1k_out: float
    enabled: bool = True

    def cost(self, tokens_in: int, tokens_out: int) -> float:
        return (tokens_in / 1000.0) * self.cost_per_1k_in + (
            tokens_out / 1000.0
        ) * self.cost_per_1k_out


UNKNOWN_COST = ModelCost("<unknown>", 0.0, 0.0, enabled=False)


def load_model_costs(path: str | Path | None) -> dict[str, ModelCost]:
    """读 `api/models.yaml`（或同结构文件）。缺失字段按 0 处理并视为已知。"""
    if path is None:
        return {}
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"models registry not found: {p}")
    doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    models = doc.get("models") or []
    if not isinstance(models, list):
        raise ValueError("models registry: `models` must be a list")
    out: dict[str, ModelCost] = {}
    for entry in models:
        if not isinstance(entry, Mapping) or not entry.get("id"):
            raise ValueError("models registry: every entry needs `id`")
        out[str(entry["id"])] = ModelCost(
            model_id=str(entry["id"]),
            cost_per_1k_in=float(entry.get("cost_per_1k_in") or 0.0),
            cost_per_1k_out=float(entry.get("cost_per_1k_out") or 0.0),
            enabled=bool(entry.get("enabled", True)),
        )
    return out


# ---------------------------------------------------------------------------
# 聚合
# ---------------------------------------------------------------------------


def _bucket() -> dict[str, Any]:
    return {"calls": 0, "tokens": 0, "cost": 0.0, "cost_unknown_calls": 0}


def _add(bucket: dict[str, Any], tokens: int, cost: float, unknown: bool) -> None:
    bucket["calls"] += 1
    bucket["tokens"] += tokens
    bucket["cost"] += cost
    if unknown:
        bucket["cost_unknown_calls"] += 1


def _round(bucket: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "calls": int(bucket["calls"]),
        "tokens": int(bucket["tokens"]),
        "cost": round(float(bucket["cost"]), 8),
        "cost_unknown_calls": int(bucket["cost_unknown_calls"]),
    }


def aggregate(
    records: Iterable[Mapping[str, Any]],
    costs: Mapping[str, ModelCost] | None = None,
) -> dict[str, Any]:
    """按 tenant / model / task / side_effect 四个维度聚合 tokens 与成本。"""
    costs = costs or {}
    totals = _bucket()
    by_tenant: dict[str, dict[str, Any]] = {}
    by_model: dict[str, dict[str, Any]] = {}
    by_task: dict[str, dict[str, Any]] = {}
    by_side_effect: dict[str, dict[str, Any]] = {}
    token_split_assumed = 0
    unknown_models: set[str] = set()

    for rec in records:
        if not isinstance(rec, Mapping):
            continue
        tokens = int(rec.get("tokens") or 0)
        model_id = str(rec.get("model_id") or "<unknown>")
        mc = costs.get(model_id)
        if mc is None:
            mc = UNKNOWN_COST
            unknown_models.add(model_id)
        # 只有总数：按 output 单价折算，并记录假设
        tokens_in, tokens_out = 0, tokens
        if "tokens_in" in rec or "tokens_out" in rec:
            tokens_in = int(rec.get("tokens_in") or 0)
            tokens_out = int(rec.get("tokens_out") or 0)
        else:
            token_split_assumed += 1
        cost = mc.cost(tokens_in, tokens_out)
        unknown = not mc.enabled
        tenant = str(rec.get("tenant_id") or "default")
        task = str(rec.get("task_id") or "<unknown>")
        side = str(rec.get("side_effect") or "unknown")

        _add(totals, tokens, cost, unknown)
        _add(by_tenant.setdefault(tenant, _bucket()), tokens, cost, unknown)
        _add(by_model.setdefault(model_id, _bucket()), tokens, cost, unknown)
        _add(by_task.setdefault(task, _bucket()), tokens, cost, unknown)
        _add(by_side_effect.setdefault(side, _bucket()), tokens, cost, unknown)

    return {
        "totals": _round(totals),
        "by_tenant": {k: _round(v) for k, v in sorted(by_tenant.items())},
        "by_model": {k: _round(v) for k, v in sorted(by_model.items())},
        "by_task": {k: _round(v) for k, v in sorted(by_task.items())},
        "by_side_effect": {k: _round(v) for k, v in sorted(by_side_effect.items())},
        "cost_unknown_models": sorted(unknown_models),
        "token_split": "output_only" if token_split_assumed else "declared",
        "token_split_assumed_records": token_split_assumed,
        "notes": [
            "TrajectoryRecord 只有 tokens 总数；成本按 output 单价折算（token_split=output_only）。",
            "模型不在注册表时成本记 0 且 cost_unknown_calls > 0，不猜单价。",
        ],
    }


# ---------------------------------------------------------------------------
# 预算
# ---------------------------------------------------------------------------


def _today(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d")


@dataclass(frozen=True)
class TenantLimit:
    daily_tokens: int | None = None
    daily_cost: float | None = None
    warn_at: float = 0.8

    def is_unlimited(self) -> bool:
        return not self.daily_tokens and not self.daily_cost


@dataclass
class BudgetLimits:
    defaults: TenantLimit = field(default_factory=TenantLimit)
    tenants: dict[str, TenantLimit] = field(default_factory=dict)
    calibrated: bool = False
    source: str | None = None

    @property
    def limited(self) -> bool:
        if not self.defaults.is_unlimited():
            return True
        return any(not lim.is_unlimited() for lim in self.tenants.values())

    def for_tenant(self, tenant_id: str) -> TenantLimit:
        return self.tenants.get(tenant_id, self.defaults)

    @classmethod
    def empty(cls, *, source: str | None = None) -> "BudgetLimits":
        return cls(defaults=TenantLimit(), tenants={}, calibrated=False, source=source)

    @classmethod
    def from_path(cls, path: str | Path | None) -> "BudgetLimits":
        if path is None:
            return cls.empty()
        p = Path(path)
        if not p.is_file():
            raise FileNotFoundError(f"budget limits not found: {p}")
        doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        if not isinstance(doc, Mapping):
            raise ValueError("budget limits: top level must be a mapping")

        def _limit(raw: Mapping[str, Any]) -> TenantLimit:
            tokens = raw.get("daily_tokens")
            cost = raw.get("daily_cost")
            warn = float(raw.get("warn_at", 0.8))
            if not (0.0 < warn <= 1.0):
                raise ValueError("budget limits: warn_at must be in (0, 1]")
            return TenantLimit(
                daily_tokens=int(tokens) if tokens not in (None, 0) else None,
                daily_cost=float(cost) if cost not in (None, 0) else None,
                warn_at=warn,
            )

        defaults = _limit(doc.get("defaults") or {})
        tenants_raw = doc.get("tenants") or {}
        if not isinstance(tenants_raw, Mapping):
            raise ValueError("budget limits: `tenants` must be a mapping")
        tenants = {str(k): _limit(v or {}) for k, v in tenants_raw.items()}
        return cls(
            defaults=defaults,
            tenants=tenants,
            calibrated=bool(doc.get("calibrated", False)),
            source=str(p),
        )


class BudgetLedger:
    """SQLite 预算账本。`check()` 是唯一裁决口径。"""

    def __init__(self, path: str | Path, limits: BudgetLimits | None = None) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.limits = limits or BudgetLimits.empty()
        # FastAPI 的同步端点跑在线程池里 → 连接必须跨线程可用，并用锁串行化。
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS budget_charges (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tenant TEXT NOT NULL,
                day TEXT NOT NULL,
                tokens_in INTEGER NOT NULL DEFAULT 0,
                tokens_out INTEGER NOT NULL DEFAULT 0,
                cost REAL NOT NULL DEFAULT 0,
                source TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_budget_tenant_day ON budget_charges(tenant, day)"
        )
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- 写 -------------------------------------------------------------
    def charge(
        self,
        tenant_id: str,
        *,
        tokens_in: int = 0,
        tokens_out: int = 0,
        cost: float = 0.0,
        source: str | None = None,
        day: str | None = None,
    ) -> dict[str, Any]:
        if not tenant_id:
            raise ValueError("tenant_id is required")
        tokens_in, tokens_out = int(tokens_in), int(tokens_out)
        if tokens_in < 0 or tokens_out < 0:
            raise ValueError("token counts must be >= 0")
        d = day or _today()
        with self._lock:
            self._conn.execute(
                "INSERT INTO budget_charges(tenant, day, tokens_in, tokens_out, cost, source, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    tenant_id,
                    d,
                    tokens_in,
                    tokens_out,
                    float(cost),
                    source,
                    datetime.now(timezone.utc).isoformat(timespec="seconds"),
                ),
            )
            self._conn.commit()
            return self.snapshot(tenant_id, day=d)

    # -- 读 -------------------------------------------------------------
    def snapshot(self, tenant_id: str, *, day: str | None = None) -> dict[str, Any]:
        d = day or _today()
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(SUM(tokens_in),0) AS ti, COALESCE(SUM(tokens_out),0) AS to_,"
                " COALESCE(SUM(cost),0) AS c, COUNT(*) AS n"
                " FROM budget_charges WHERE tenant = ? AND day = ?",
                (tenant_id, d),
            ).fetchone()
        lim = self.limits.for_tenant(tenant_id)
        used_tokens = int(row["ti"]) + int(row["to_"])
        return {
            "tenant": tenant_id,
            "day": d,
            "tokens_in": int(row["ti"]),
            "tokens_out": int(row["to_"]),
            "tokens": used_tokens,
            "cost": round(float(row["c"]), 8),
            "charges": int(row["n"]),
            "limit": {
                "daily_tokens": lim.daily_tokens,
                "daily_cost": lim.daily_cost,
                "warn_at": lim.warn_at,
            },
            "limited": not lim.is_unlimited(),
            "calibrated": self.limits.calibrated,
        }

    def check(self, tenant_id: str, *, day: str | None = None) -> dict[str, Any]:
        snap = self.snapshot(tenant_id, day=day)
        lim = self.limits.for_tenant(tenant_id)
        if lim.is_unlimited():
            snap.update({"status": "allow", "ratio": 0.0, "reasons": ["unlimited"]})
            return snap
        ratios: list[tuple[str, float]] = []
        if lim.daily_tokens:
            ratios.append(("tokens", snap["tokens"] / float(lim.daily_tokens)))
        if lim.daily_cost:
            ratios.append(("cost", snap["cost"] / float(lim.daily_cost)))
        ratio = max((r for _, r in ratios), default=0.0)
        reasons: list[str] = []
        if ratio >= 1.0:
            status = "block"
            reasons = [f"{name}_exhausted" for name, r in ratios if r >= 1.0]
        elif ratio >= lim.warn_at:
            status = "warn"
            reasons = [f"{name}_near_limit" for name, r in ratios if r >= lim.warn_at]
        else:
            status = "allow"
        snap.update({"status": status, "ratio": round(ratio, 6), "reasons": reasons})
        return snap


def charge_from_trajectory(
    ledger: BudgetLedger,
    records: Iterable[Mapping[str, Any]],
    costs: Mapping[str, ModelCost] | None = None,
    *,
    source: str = "trajectory",
) -> dict[str, int]:
    """把一批轨迹记录按租户入账（用于离线回填）。返回 {tenant: 入账条数}。"""
    costs = costs or {}
    counts: dict[str, int] = {}
    for rec in records:
        tenant = str(rec.get("tenant_id") or "default")
        tokens = int(rec.get("tokens") or 0)
        model_id = str(rec.get("model_id") or "<unknown>")
        mc = costs.get(model_id, UNKNOWN_COST)
        cost = mc.cost(0, tokens)
        ledger.charge(
            tenant,
            tokens_in=0,
            tokens_out=tokens,
            cost=cost,
            source=source,
        )
        counts[tenant] = counts.get(tenant, 0) + 1
    return counts


def read_trajectory(path: str | Path) -> list[dict[str, Any]]:
    import json

    p = Path(path)
    out: list[dict[str, Any]] = []
    for line in p.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line:
            continue
        out.append(json.loads(line))
    return out


def read_trajectory_dir(path: str | Path) -> list[dict[str, Any]]:
    """递归读目录下所有 `trajectory.jsonl`。"""
    p = Path(path)
    if p.is_file():
        return read_trajectory(p)
    if not p.is_dir():
        raise FileNotFoundError(f"trajectory path not found: {p}")
    rows: list[dict[str, Any]] = []
    for f in sorted(p.rglob("trajectory.jsonl")):
        rows.extend(read_trajectory(f))
    return rows


def _pct(a: float, b: float) -> float:
    return 0.0 if not b else a / b


def format_report(report: Mapping[str, Any]) -> str:
    """人读表（markdown），用于 `scripts/cost_report.py` 与文档。"""
    lines = [
        "# 成本报告",
        "",
        f"- 记录数：{report['totals']['calls']}　tokens：{report['totals']['tokens']}　"
        f"成本：{report['totals']['cost']}　"
        f"未知单价记录：{report['totals']['cost_unknown_calls']}",
        f"- 口径：`token_split={report['token_split']}`（TrajectoryRecord 无 in/out 拆分）",
        "",
        "## 按租户",
        "",
        "| tenant | calls | tokens | cost | 占比 |",
        "|---|---:|---:|---:|---:|",
    ]
    total_tokens = report["totals"]["tokens"] or 1
    for tenant, b in report["by_tenant"].items():
        lines.append(
            f"| {tenant} | {b['calls']} | {b['tokens']} | {b['cost']} | "
            f"{math.floor(_pct(b['tokens'], total_tokens) * 1000) / 10}% |"
        )
    lines += ["", "## 按模型", "", "| model | calls | tokens | cost |", "|---|---:|---:|---:|"]
    for model, b in report["by_model"].items():
        lines.append(f"| {model} | {b['calls']} | {b['tokens']} | {b['cost']} |")
    lines += ["", "## 按副作用类型", "", "| side_effect | calls | tokens | cost |", "|---|---:|---:|---:|"]
    for side, b in report["by_side_effect"].items():
        lines.append(f"| {side} | {b['calls']} | {b['tokens']} | {b['cost']} |")
    if report["cost_unknown_models"]:
        lines += ["", f"> 未注册单价的模型：{', '.join(report['cost_unknown_models'])}"]
    return "\n".join(lines) + "\n"
