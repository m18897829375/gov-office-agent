"""轨迹指标测试（N/M 口径）。"""

from __future__ import annotations

import pytest

from gov_harness.metrics import Metrics, compute_from_trajectory
from gov_harness.models import ErrorKind, Verdict


def make_metrics() -> Metrics:
    m = Metrics()
    m.record_call(
        task_id="t1", tool="lab.read_doc", verdict=Verdict.ALLOW, is_write=False, error_kind=None, dedup_hit=False
    )
    m.record_call(
        task_id="t1",
        tool="lab.write_record",
        verdict=Verdict.REQUIRE_APPROVAL,
        is_write=True,
        error_kind=ErrorKind.TIMEOUT,
        dedup_hit=False,
    )
    m.record_call(
        task_id="t2", tool="lab.read_doc", verdict=Verdict.ALLOW, is_write=False, error_kind=None, dedup_hit=True
    )
    return m


def test_tool_error_rate() -> None:
    snapshot = make_metrics().snapshot()
    assert snapshot["total_calls"] == 3
    assert snapshot["tool_error_rate"] == pytest.approx(1 / 3)


def test_retry_rate() -> None:
    m = make_metrics()
    m.record_retry()
    assert m.snapshot()["retry_rate"] == pytest.approx(1 / 3)


def test_verify_failure_rate() -> None:
    m = make_metrics()
    m.record_verify_failure()
    snapshot = m.snapshot()
    assert snapshot["verify_failures"] == 1
    assert snapshot["verify_failure_rate"] == pytest.approx(1 / 1)


def test_verify_failure_rate_without_writes() -> None:
    m = Metrics()
    m.record_call(
        task_id="t1", tool="lab.read_doc", verdict=Verdict.ALLOW, is_write=False, error_kind=None, dedup_hit=False
    )
    assert m.snapshot()["verify_failure_rate"] == 0.0


def test_duplicate_side_effects_counts_repeats() -> None:
    m = Metrics()
    m.record_execution("t1:r1")
    assert m.duplicate_side_effects == 0
    m.record_execution("t1:r1")
    assert m.duplicate_side_effects == 1
    m.record_execution("t1:r2")
    assert m.duplicate_side_effects == 1
    assert m.snapshot()["duplicate_side_effects"] == 1


def test_steps_per_task() -> None:
    snapshot = make_metrics().snapshot()
    assert snapshot["steps_per_task"]["tasks"] == 2
    assert snapshot["steps_per_task"]["per_task"] == {"t1": 2, "t2": 1}
    assert snapshot["steps_per_task"]["mean"] == pytest.approx(1.5)
    assert snapshot["steps_per_task"]["max"] == 2


def test_approval_latency_p95() -> None:
    m = Metrics()
    for value in (10.0, 20.0, 30.0, 40.0, 100.0):
        m.record_approval(value)
    snapshot = m.snapshot()
    assert snapshot["approval_count"] == 5
    assert snapshot["approval_latency_p95_ms"] == 100.0


def test_snapshot_is_a_copy() -> None:
    m = make_metrics()
    snapshot = m.snapshot()
    snapshot["steps_per_task"]["per_task"]["t1"] = 999
    assert m.snapshot()["steps_per_task"]["per_task"]["t1"] == 2


def test_compute_from_trajectory() -> None:
    records = [
        {"task_id": "t1", "error_kind": None, "verdict": "allow", "dedup_hit": False},
        {"task_id": "t1", "error_kind": "timeout", "verdict": "allow", "dedup_hit": False},
        {"task_id": "t2", "error_kind": None, "verdict": "require_approval", "dedup_hit": True},
    ]
    summary = compute_from_trajectory(records)
    assert summary["total_calls"] == 3
    assert summary["tool_error_rate"] == pytest.approx(1 / 3)
    assert summary["steps_per_task_mean"] == pytest.approx(1.5)
    assert summary["dedup_hits"] == 1
    assert summary["approval_required"] == 1


def test_compute_from_empty_trajectory() -> None:
    summary = compute_from_trajectory([])
    assert summary["total_calls"] == 0
    assert summary["tool_error_rate"] == 0.0
    assert summary["steps_per_task_mean"] == 0.0
