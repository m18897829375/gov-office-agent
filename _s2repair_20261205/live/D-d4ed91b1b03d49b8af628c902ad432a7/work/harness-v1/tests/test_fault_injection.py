"""三类故障注入的断言（T21）：F1 重试耗尽 / F2 校验失败补偿 / F3 崩溃重放。

直接调用 `scripts/inject_fault.py` 里的三个函数，断言"终态 + 审计 + 死信 + 重复副作用"。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "inject_fault.py"


@pytest.fixture(scope="module")
def faults():
    spec = importlib.util.spec_from_file_location("inject_fault", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def test_f1_retry_exhausted_no_compensation(faults, tmp_path: Path) -> None:
    data = faults.f1_retry_exhausted(tmp_path)
    assert data["fault"] == "F1_retry_exhausted"
    assert data["ok"] is False
    assert data["error_kind"] == "upstream_unavailable"
    assert data["attempts"] == 2, "max_attempts=2 应恰好尝试两次"
    assert data["tool_failed_events"] == 2
    assert data["retry_rate"] == 1.0
    assert data["compensation_triggered"] is False, "读类失败不得触发补偿"
    assert data["dead_letters"] == [], "读类失败不得入死信"
    assert data["audit_chain_ok"] is True


def test_f2_verify_failed_compensates_and_blocks(faults, tmp_path: Path) -> None:
    data = faults.f2_verify_failed(tmp_path)
    assert data["fault"] == "F2_verify_failed"
    assert data["blocked"] is True
    assert (data["reason"] or "").startswith("verify_failed")
    assert data["compensation_triggered"] is True
    assert data["compensation_status"] == "ok"
    assert data["compensation_tool"] == "lab.delete_record"
    assert data["task_status"] == "blocked"
    assert data["effects"] == 0, "补偿必须删掉残留记录"
    assert data["dead_letters"] == [], "补偿成功不应进死信"
    assert data["audit_chain_ok"] is True


def test_f2_audit_order_verify_then_compensation(faults, tmp_path: Path) -> None:
    data = faults.f2_verify_failed(tmp_path)
    kinds = data["audit_kinds"]
    assert kinds.index("verify.failed") < kinds.index("compensation.applied")


def test_f3_crash_replay_single_side_effect(faults, tmp_path: Path) -> None:
    data = faults.f3_crash_replay(tmp_path)
    assert data["fault"] == "F3_crash_replay"
    assert data["child_returncode"] == 9
    assert data["effect_count_after_crash"] == 1
    assert data["effect_count_after_replay"] == 1, "重放不得再写一次"
    assert data["duplicate_side_effects"] == 0
    assert data["audit_chain_ok"] is True


def test_f3_no_false_dead_letter(faults, tmp_path: Path) -> None:
    data = faults.f3_crash_replay(tmp_path)
    assert data["dead_letters"] == [], "崩溃重放成功不应产生死信"
