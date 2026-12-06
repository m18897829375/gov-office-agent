"""轨迹 schema 与落盘测试（O 子系统入口）。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from gov_harness.cli import make_ctx
from gov_harness.models import (
    M1_TRAJECTORY_FIELDS,
    Clearance,
    ErrorKind,
    Protocol_,
    TrajectoryRecord,
    Verdict,
)
from gov_harness.trajectory import (
    TrajectoryError,
    TrajectoryWriter,
    read_trajectory,
    required_fields,
    summarize,
)


def make_record(**overrides) -> TrajectoryRecord:
    data = dict(
        task_id="task-1",
        session_id="sess-1",
        step=1,
        tool="lab.read_doc",
        protocol=Protocol_.BUILTIN,
        args_digest="sha256:args",
        result_digest="sha256:res",
        verdict=Verdict.ALLOW,
        approval_id=None,
        latency_ms=12,
        tokens=3,
        dedup_hit=False,
        error_kind=None,
        model_id="moe-a3b",
        prompt_fingerprint="sha256:prompt",
        policy_fingerprint="sha256:policy",
        traj_id="task-1:1:lab.read_doc",
        clearance=Clearance.INTERNAL,
        tenant_id="default",
        trace_id="trace-1",
    )
    data.update(overrides)
    return TrajectoryRecord(**data)


def test_m1_required_fields_all_present() -> None:
    data = make_record().to_dict()
    assert set(M1_TRAJECTORY_FIELDS) <= set(data)
    assert make_record().missing_required() == []


def test_o_stage_extensions_present() -> None:
    data = make_record().to_dict()
    for key in ("traj_id", "kind", "clearance", "tenant_id", "trace_id"):
        assert key in data
    assert data["kind"] == "tool_call"


def test_enums_serialized_as_values() -> None:
    data = make_record().to_dict()
    assert data["verdict"] == "allow"
    assert data["protocol"] == "builtin"
    assert data["clearance"] == "internal"
    assert data["error_kind"] is None


def test_writer_appends_one_line_per_record(tmp_path: Path) -> None:
    writer = TrajectoryWriter(tmp_path / "trajectory.jsonl")
    writer.append(make_record())
    writer.append(make_record(tool="lab.write_record", verdict=Verdict.REQUIRE_APPROVAL))
    assert writer.count() == 2
    lines = (tmp_path / "trajectory.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0])["tool"] == "lab.read_doc"


def test_reader_filters_by_task(tmp_path: Path) -> None:
    writer = TrajectoryWriter(tmp_path / "trajectory.jsonl")
    writer.append(make_record(task_id="t1"))
    writer.append(make_record(task_id="t2"))
    assert len(read_trajectory(writer.path)) == 2
    assert len(read_trajectory(writer.path, task_id="t1")) == 1


def test_reader_rejects_incomplete_records(tmp_path: Path) -> None:
    path = tmp_path / "bad.jsonl"
    payload = make_record().to_dict()
    payload.pop("policy_fingerprint")
    path.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")
    with pytest.raises(TrajectoryError):
        read_trajectory(path)


def test_writer_rejects_record_with_missing_required(tmp_path: Path) -> None:
    writer = TrajectoryWriter(tmp_path / "trajectory.jsonl")
    stub = SimpleNamespace(
        to_dict=lambda: {"task_id": "t"},
        missing_required=lambda: ["tool", "protocol"],
    )
    with pytest.raises(TrajectoryError):
        writer.append(stub)  # type: ignore[arg-type]


def test_summarize_counts() -> None:
    rows = [
        make_record().to_dict(),
        make_record(verdict=Verdict.DENY).to_dict(),
        make_record(dedup_hit=True, error_kind=ErrorKind.TIMEOUT).to_dict(),
    ]
    summary = summarize(rows)
    assert summary == {"records": 3, "tasks": 1, "denied": 1, "dedup_hits": 1, "errors": 1}


def test_required_fields_helper() -> None:
    assert required_fields() == M1_TRAJECTORY_FIELDS
    assert len(required_fields()) == 16


def test_gateway_denied_call_still_emits_trajectory(rt, task) -> None:
    ctx = make_ctx(rt, task, role="clerk")
    rt.gateway.invoke("lab.write_record", {"record_id": "r1", "text": "t"}, ctx)
    records = rt.trajectory.read_all()
    assert len(records) == 1
    assert records[0]["verdict"] == "deny"
    assert records[0]["result_digest"] is None
    assert records[0]["tenant_id"] == "default"


def test_trajectory_has_no_raw_args(rt, task) -> None:
    ctx = make_ctx(rt, task, role="clerk", clearance=Clearance.PUBLIC)
    rt.gateway.invoke("lab.read_doc", {"doc_id": "d1"}, ctx)
    raw = (rt.root / "trajectory.jsonl").read_text(encoding="utf-8")
    assert "doc_id" not in raw, "轨迹只存摘要，不得落原文字段名"
    assert "云山县" not in raw, "轨迹不得包含原文内容"
