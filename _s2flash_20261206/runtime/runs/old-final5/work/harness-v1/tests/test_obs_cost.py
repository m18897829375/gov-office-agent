#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""成本归因与预算账本的测试（T31 = T-20 剩余缺口）。

覆盖：模型单价读取、四维聚合、未知单价不猜、token 拆分假设、
预算上限解析与校验、账本跨重启恢复、warn/block 阈值与 reasons、
轨迹入账、报告渲染、目录读取。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from obs.cost import (  # noqa: E402
    BudgetLedger,
    BudgetLimits,
    TenantLimit,
    aggregate,
    charge_from_trajectory,
    format_report,
    load_model_costs,
    read_trajectory_dir,
)

MODELS_YAML = """
version: 1
models:
  - id: m-cheap
    cost_per_1k_in: 1.0
    cost_per_1k_out: 2.0
    enabled: true
  - id: m-free
    cost_per_1k_in: 0
    cost_per_1k_out: 0
    enabled: true
"""

LIMITS_YAML = """
version: 1
calibrated: false
defaults:
  daily_tokens: 1000000
  daily_cost: 0
  warn_at: 0.8
tenants:
  t1:
    daily_tokens: 1000
    daily_cost: 0
    warn_at: 0.8
"""


def _models(tmp_path: Path) -> dict:
    p = tmp_path / "models.yaml"
    p.write_text(MODELS_YAML, encoding="utf-8")
    return load_model_costs(p)


def _ledger(tmp_path: Path, *, tokens: int = 1000) -> BudgetLedger:
    p = tmp_path / "limits.yaml"
    p.write_text(
        LIMITS_YAML.replace("daily_tokens: 1000", f"daily_tokens: {tokens}"),
        encoding="utf-8",
    )
    return BudgetLedger(tmp_path / "budget.db", BudgetLimits.from_path(p))


def test_load_model_costs_reads_costs(tmp_path: Path) -> None:
    costs = _models(tmp_path)
    assert set(costs) == {"m-cheap", "m-free"}
    assert costs["m-cheap"].cost(1000, 1000) == pytest.approx(3.0)
    assert costs["m-free"].cost(1000, 1000) == 0.0


def test_load_model_costs_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_model_costs(tmp_path / "nope.yaml")


def test_aggregate_dimensions_and_cost(tmp_path: Path) -> None:
    costs = _models(tmp_path)
    records = [
        {"tenant_id": "t1", "task_id": "task-a", "model_id": "m-cheap", "tokens": 1000, "side_effect": "write"},
        {"tenant_id": "t1", "task_id": "task-a", "model_id": "m-cheap", "tokens": 500, "side_effect": "none"},
        {"tenant_id": "t2", "task_id": "task-b", "model_id": "m-free", "tokens": 200, "side_effect": "none"},
    ]
    rep = aggregate(records, costs)
    assert rep["totals"]["calls"] == 3
    assert rep["totals"]["tokens"] == 1700
    # 按 output 单价：1500*2/1000 = 3.0
    assert rep["totals"]["cost"] == pytest.approx(3.0)
    assert rep["by_tenant"]["t1"]["tokens"] == 1500
    assert rep["by_tenant"]["t2"]["cost"] == 0.0
    assert rep["by_task"]["task-a"]["calls"] == 2
    assert rep["by_side_effect"]["write"]["calls"] == 1
    assert rep["token_split"] == "output_only"


def test_aggregate_unknown_model_does_not_guess(tmp_path: Path) -> None:
    costs = _models(tmp_path)
    rep = aggregate(
        [{"tenant_id": "t1", "task_id": "x", "model_id": "mystery", "tokens": 900}],
        costs,
    )
    assert rep["totals"]["cost"] == 0.0
    assert rep["totals"]["cost_unknown_calls"] == 1
    assert rep["cost_unknown_models"] == ["mystery"]


def test_aggregate_uses_declared_split_when_present(tmp_path: Path) -> None:
    costs = _models(tmp_path)
    rep = aggregate(
        [{"tenant_id": "t1", "task_id": "x", "model_id": "m-cheap", "tokens_in": 1000, "tokens_out": 1000}],
        costs,
    )
    assert rep["token_split"] == "declared"
    assert rep["totals"]["cost"] == pytest.approx(3.0)


def test_budget_limits_parse_and_validate(tmp_path: Path) -> None:
    p = tmp_path / "limits.yaml"
    p.write_text(LIMITS_YAML, encoding="utf-8")
    limits = BudgetLimits.from_path(p)
    assert limits.limited is True
    assert limits.calibrated is False
    assert limits.for_tenant("t1").daily_tokens == 1000
    assert limits.for_tenant("other").daily_tokens == 1000000

    bad = tmp_path / "bad.yaml"
    bad.write_text("version: 1\ndefaults:\n  warn_at: 2.0\n", encoding="utf-8")
    with pytest.raises(ValueError):
        BudgetLimits.from_path(bad)


def test_empty_limits_mean_unlimited(tmp_path: Path) -> None:
    ledger = BudgetLedger(tmp_path / "b.db", BudgetLimits.empty())
    snap = ledger.check("t1")
    assert snap["status"] == "allow"
    assert snap["limited"] is False
    assert snap["reasons"] == ["unlimited"]


def test_ledger_charge_persists_across_reopen(tmp_path: Path) -> None:
    limits = BudgetLimits(defaults=TenantLimit(daily_tokens=10_000), tenants={})
    db = tmp_path / "budget.db"
    first = BudgetLedger(db, limits)
    first.charge("t1", tokens_in=100, tokens_out=200, cost=0.5, source="test")
    first.close()

    second = BudgetLedger(db, limits)
    snap = second.snapshot("t1")
    second.close()
    assert snap["tokens"] == 300
    assert snap["cost"] == pytest.approx(0.5)
    assert snap["charges"] == 1


def test_check_warn_then_block(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path, tokens=1000)
    try:
        ledger.charge("t1", tokens_out=799)
        assert ledger.check("t1")["status"] == "allow"

        ledger.charge("t1", tokens_out=1)  # 800 / 1000 = 80%
        warn = ledger.check("t1")
        assert warn["status"] == "warn"
        assert warn["ratio"] == pytest.approx(0.8)
        assert "tokens_near_limit" in warn["reasons"]

        ledger.charge("t1", tokens_out=200)  # 1000 / 1000
        block = ledger.check("t1")
        assert block["status"] == "block"
        assert "tokens_exhausted" in block["reasons"]
    finally:
        ledger.close()


def test_check_ignores_other_tenants(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path, tokens=1000)
    try:
        # t2 的用量不得影响 t1（t2 走 defaults 的大额度）
        ledger.charge("t2", tokens_out=5000)
        assert ledger.check("t1")["status"] == "allow"
        assert ledger.snapshot("t1")["tokens"] == 0

        # t1 打满后只影响 t1
        ledger.charge("t1", tokens_out=1000)
        assert ledger.check("t1")["status"] == "block"
        assert ledger.check("t2")["status"] == "allow"
    finally:
        ledger.close()


def test_charge_from_trajectory_counts_per_tenant(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path)
    try:
        counts = charge_from_trajectory(
            ledger,
            [
                {"tenant_id": "t1", "model_id": "m-free", "tokens": 10},
                {"tenant_id": "t1", "model_id": "m-free", "tokens": 20},
                {"tenant_id": "t2", "model_id": "m-cheap", "tokens": 30},
            ],
            _models(tmp_path),
        )
        assert counts == {"t1": 2, "t2": 1}
    finally:
        ledger.close()


def test_format_report_contains_tables(tmp_path: Path) -> None:
    rep = aggregate(
        [{"tenant_id": "t1", "task_id": "a", "model_id": "m-cheap", "tokens": 1000, "side_effect": "write"}],
        _models(tmp_path),
    )
    md = format_report(rep)
    assert "按租户" in md and "| t1 |" in md and "按模型" in md


def test_read_trajectory_dir_reads_nested_files(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "trajectory.jsonl").write_text(
        json.dumps({"tenant_id": "t1", "tokens": 5}) + "\n", encoding="utf-8"
    )
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "trajectory.jsonl").write_text(
        json.dumps({"tenant_id": "t1", "tokens": 7}) + "\n", encoding="utf-8"
    )
    rows = read_trajectory_dir(tmp_path)
    assert len(rows) == 2
    assert sum(int(r["tokens"]) for r in rows) == 12
