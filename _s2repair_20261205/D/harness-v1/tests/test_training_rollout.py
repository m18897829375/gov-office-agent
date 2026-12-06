"""Rollout 测试：录制计划（dry-run）与离线回放。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HARNESS_ROOT = Path(__file__).resolve().parents[1]
if str(HARNESS_ROOT) not in sys.path:
    sys.path.insert(0, str(HARNESS_ROOT))

from training.rollout import (  # noqa: E402
    RolloutError,
    build_record_command,
    record,
    replay,
    session_to_records,
)


def _task(tmp_path: Path) -> Path:
    p = tmp_path / "task.txt"
    p.write_text("请处理", encoding="utf-8")
    return p


def test_build_record_command_refuses_danger(tmp_path: Path) -> None:
    with pytest.raises(RolloutError):
        build_record_command(_task(tmp_path), tmp_path / "out", permission_mode="danger-full-access")


def test_build_record_command_flags(tmp_path: Path) -> None:
    plan = build_record_command(_task(tmp_path), tmp_path / "out", profile="p1")
    joined = " ".join(plan["cmd"])
    assert "--json" in joined and "--permission-mode read-only" in joined
    assert "danger-full-access" not in joined
    assert plan["requires_gpu"] is True
    assert plan["env"]["DSH_HOME"].endswith("dsh-home")


def test_record_dry_run_writes_plan_not_events(tmp_path: Path) -> None:
    out = tmp_path / "out"
    result = record(_task(tmp_path), out)
    assert result["executed"] is False
    assert (out / "record-plan.json").is_file()
    assert not (out / "events.jsonl").exists()


def _session(path: Path) -> Path:
    rows = [
        {"type": "session", "version": 4, "id": "s-replay", "cwd": "C:/w"},
        {"type": "turn/start", "seq": 6, "time": 1000, "data": {"turn": 1}},
        {"type": "step/start", "seq": 8, "time": 1001, "data": {"turn": 1, "step": 1}},
        {"type": "request/header", "seq": 9, "time": 1002, "data": {"header": {"config": {"model": "moe-a3b"}}}},
        {
            "type": "tool/call",
            "seq": 10,
            "time": 1005,
            "data": {"turn": 1, "step": 1, "callId": "c1", "name": "mcp__x__read", "arguments": '{"p": 1}'},
        },
        {
            "type": "tool/result",
            "seq": 11,
            "time": 1010,
            "data": {
                "turn": 1,
                "step": 1,
                "message": {"role": "tool", "toolCallId": "c1", "content": [{"type": "text", "text": "ok"}]},
            },
        },
        {"type": "turn/end", "seq": 12, "time": 1012, "data": {"turn": 1, "reason": {"kind": "completed"}}},
    ]
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    return path


def test_session_to_records_fields_and_latency(tmp_path: Path) -> None:
    records, meta = session_to_records(_session(tmp_path / "s.jsonl"))
    assert len(records) == 1
    rec = records[0]
    for field in (
        "task_id",
        "session_id",
        "step",
        "tool",
        "protocol",
        "args_digest",
        "result_digest",
        "verdict",
        "approval_id",
        "latency_ms",
        "tokens",
        "dedup_hit",
        "error_kind",
        "model_id",
        "prompt_fingerprint",
        "policy_fingerprint",
    ):
        assert field in rec, field
    assert rec["latency_ms"] == 5
    assert rec["protocol"] == "mcp"
    assert rec["verdict"] == "allow"
    assert meta["verdict_source"] == "result_derived"
    assert meta["tool_calls"] == 1


def test_replay_writes_metrics(tmp_path: Path) -> None:
    out = tmp_path / "replay"
    result = replay(_session(tmp_path / "s.jsonl"), out)
    assert (out / "trajectory.jsonl").is_file()
    assert (out / "metrics.json").is_file()
    assert (out / "timeline.md").is_file()
    metrics = result["metrics"]
    assert metrics["steps_per_task"]["mean"] == 1.0
    assert metrics["_replay"]["records"] == 1
    assert result["meta"]["verdict_source"] == "result_derived"


def test_session_missing_raises() -> None:
    with pytest.raises(RolloutError):
        session_to_records(Path("nope-session.jsonl"))
