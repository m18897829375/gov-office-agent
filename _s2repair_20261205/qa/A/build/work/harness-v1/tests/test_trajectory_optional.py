"""轨迹可选字段（side_effect / attempt）的发射、校验与指标口径测试。

来源：T18（2026-11-24，E148）——为消除轨迹指标的"代理口径"而新增两个可选字段。
断言三件事：
1. 旧记录（无新字段）仍可算，但报告必须 `proxy=true` 且来源标 proxy；
2. 新记录用真字段精确计算（retry 用 attempt、duplicate 用 side_effect）；
3. 非法取值不得被静默忽略（计入 invalid_records 或直接抛错）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HARNESS = Path(__file__).resolve().parents[1]
EVAL = HARNESS / "eval"
if str(EVAL) not in sys.path:
    sys.path.insert(0, str(EVAL))

import trajectory_metrics as tm  # noqa: E402

from conftest import approve, ctx_for  # noqa: E402
from gov_harness.trajectory import TrajectoryError, read_trajectory  # noqa: E402


def _base(**over):
    record = {
        "task_id": "t1",
        "session_id": "s1",
        "step": 1,
        "tool": "lab.read_doc",
        "protocol": "builtin",
        "args_digest": "sha256:a",
        "result_digest": "sha256:r",
        "verdict": "allow",
        "approval_id": None,
        "latency_ms": 1,
        "tokens": 1,
        "dedup_hit": False,
        "error_kind": None,
        "model_id": "moe-a3b",
        "prompt_fingerprint": "sha256:p",
        "policy_fingerprint": "sha256:f",
    }
    record.update(over)
    return record


# ---------------------------------------------------------------- 旧记录（代理）
def test_legacy_records_fall_back_to_proxy() -> None:
    records = [_base(step=1), _base(step=2)]  # 无 side_effect / attempt
    payload = tm.compute(records, write_tools={"lab.write_record"})
    assert payload["proxy"] is True
    assert payload["metric_sources"]["retry"] == "proxy_prev_digest"
    assert payload["metric_sources"]["side_effect"] == "write_tools"
    assert payload["duplicate_scope"] == "write_tools:1"
    # 同 (tool, args_digest) 连续两次 → 代理口径记一次重试
    assert payload["retry_rate"] == pytest.approx(0.5)


def test_legacy_without_write_tools_is_conservative() -> None:
    payload = tm.compute([_base(step=1), _base(step=2)])
    assert payload["proxy"] is True
    assert payload["metric_sources"]["side_effect"] == "conservative_all"
    assert payload["duplicate_scope"].startswith("all_tools")
    assert payload["duplicate_side_effects"] == 1


# ---------------------------------------------------------------- 新记录（精确）
def test_attempt_field_computes_retry_precisely() -> None:
    records = [
        _base(step=1, attempt=1, side_effect="none"),
        _base(step=2, attempt=2, side_effect="none", args_digest="sha256:b"),
    ]
    payload = tm.compute(records)
    assert payload["proxy"] is False
    assert payload["metric_sources"]["retry"] == "field_attempt"
    assert payload["retry_rate"] == pytest.approx(0.5)


def test_side_effect_field_scopes_duplicates() -> None:
    """读工具重复不算副作用；写工具重复才算。"""
    reads = [
        _base(step=1, side_effect="none", args_digest="sha256:same"),
        _base(step=2, side_effect="none", args_digest="sha256:same"),
    ]
    assert tm.compute(reads)["duplicate_side_effects"] == 0
    assert tm.compute(reads)["duplicate_scope"] == "side_effect_field"

    writes = [
        _base(step=1, tool="lab.write_record", side_effect="write", args_digest="sha256:w"),
        _base(step=2, tool="lab.write_record", side_effect="write", args_digest="sha256:w"),
    ]
    assert tm.compute(writes)["duplicate_side_effects"] == 1


def test_external_side_effect_counts_as_write() -> None:
    rows = [
        _base(step=1, tool="lab.export_report", side_effect="external", args_digest="sha256:e"),
        _base(step=2, tool="lab.export_report", side_effect="external", args_digest="sha256:e"),
    ]
    assert tm.compute(rows)["duplicate_side_effects"] == 1


# ---------------------------------------------------------------- 校验
def test_invalid_side_effect_counts_as_invalid(tmp_path: Path) -> None:
    path = tmp_path / "traj.ndjson"
    path.write_text(
        json.dumps(_base(side_effect="bogus")) + "\n" + json.dumps(_base(step=2, side_effect="none")) + "\n",
        encoding="utf-8",
    )
    records, invalid, total = tm.load_records(path)
    assert total == 2
    assert len(records) == 1
    assert invalid and "invalid_side_effect" in invalid[0]["reason"]


def test_invalid_attempt_counts_as_invalid(tmp_path: Path) -> None:
    path = tmp_path / "traj.ndjson"
    path.write_text(json.dumps(_base(attempt=-1)) + "\n", encoding="utf-8")
    records, invalid, _ = tm.load_records(path)
    assert records == []
    assert invalid and "invalid_attempt" in invalid[0]["reason"]


def test_read_trajectory_rejects_invalid_side_effect(tmp_path: Path) -> None:
    path = tmp_path / "traj.ndjson"
    path.write_text(json.dumps(_base(side_effect="nope")) + "\n", encoding="utf-8")
    with pytest.raises(TrajectoryError):
        read_trajectory(path)


def test_missing_required_still_rejected(tmp_path: Path) -> None:
    broken = _base()
    broken.pop("policy_fingerprint")
    path = tmp_path / "traj.ndjson"
    path.write_text(json.dumps(broken) + "\n", encoding="utf-8")
    records, invalid, _ = tm.load_records(path)
    assert records == []
    assert invalid and "missing_fields" in invalid[0]["reason"]


# ---------------------------------------------------------------- 发射点
def test_gateway_emits_side_effect_and_attempt_for_read(rt, task) -> None:
    ctx = ctx_for(rt, task, step=1, role="clerk")
    result = rt.gateway.invoke("lab.read_doc", {"doc_id": "d1"}, ctx)
    assert result.ok

    rows = [json.loads(line) for line in rt.trajectory.path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) == 1
    assert rows[0]["side_effect"] == "none"
    assert rows[0]["attempt"] == 1


def test_gateway_emits_write_side_effect(rt, task) -> None:
    ctx = ctx_for(rt, task, step=1, role="reviewer", approver=approve())
    result = rt.gateway.invoke(
        "lab.write_record", {"record_id": "r1", "text": "hello"}, ctx
    )
    assert result.ok

    rows = [json.loads(line) for line in rt.trajectory.path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert rows[-1]["side_effect"] == "write"
    assert rows[-1]["attempt"] == 1
