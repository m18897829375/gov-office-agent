"""状态服务与幂等表测试（L 子系统）。"""

from __future__ import annotations

import pytest

from gov_harness.models import (
    ApprovalStatus,
    CallStatus,
    ErrorKind,
    JournalPhase,
    TaskStatus,
    Verdict,
)
from gov_harness.state import IdempotencyConflict


def test_create_and_get_task(rt) -> None:
    task_id = rt.ids.new("task")
    rt.store.create_task(task_id, "default", "clerk-01")
    task = rt.store.get_task(task_id)
    assert task is not None
    assert task["tenant_id"] == "default"
    assert task["status"] == TaskStatus.RUNNING.value


def test_set_task_status(rt) -> None:
    task_id = rt.ids.new("task")
    rt.store.create_task(task_id, "default", "clerk-01")
    rt.store.set_task_status(task_id, TaskStatus.BLOCKED)
    assert rt.store.task_status(task_id) == TaskStatus.BLOCKED.value
    with pytest.raises(KeyError):
        rt.store.set_task_status("missing", TaskStatus.BLOCKED)


def test_steps_begin_and_finish(rt, task) -> None:
    step_id = rt.ids.new("step")
    rt.store.begin_step(step_id, task, 1, {"cursor": 0})
    row = rt.store.get_step(step_id)
    assert row["status"] == "running"
    rt.store.finish_step(step_id, "done", {"cursor": 1})
    assert rt.store.get_step(step_id)["status"] == "done"
    with pytest.raises(KeyError):
        rt.store.finish_step("missing", "done")


def test_tool_call_lifecycle(rt, task) -> None:
    call_id = rt.ids.new("tc")
    rt.store.record_tool_call(
        call_id,
        task_id=task,
        step=1,
        tool="lab.read_doc",
        args_digest="sha256:args",
        verdict=Verdict.ALLOW,
        status=CallStatus.PENDING,
    )
    rt.store.update_tool_call(
        call_id, status=CallStatus.COMMITTED, result_digest="sha256:res", tokens=3
    )
    row = rt.store.get_tool_call(call_id)
    assert row["status"] == CallStatus.COMMITTED.value
    assert row["result_digest"] == "sha256:res"
    assert row["tokens"] == 3


def test_update_tool_call_rejects_unknown_fields(rt, task) -> None:
    call_id = rt.ids.new("tc")
    rt.store.record_tool_call(
        call_id,
        task_id=task,
        step=1,
        tool="lab.read_doc",
        args_digest="sha256:a",
        verdict=Verdict.ALLOW,
        status=CallStatus.PENDING,
    )
    with pytest.raises(KeyError):
        rt.store.update_tool_call(call_id, bogus=1)


def test_idempotency_claim_then_inflight_then_hit(rt) -> None:
    first = rt.store.claim_idempotency("k1", "lab.write_record", "sha256:args")
    assert first.status == "claimed"
    second = rt.store.claim_idempotency("k1", "lab.write_record", "sha256:args")
    assert second.status == "inflight"
    rt.store.store_envelope(
        "k1", {"status": "committed", "result": {"ok": True}, "result_digest": "sha256:res"}
    )
    third = rt.store.claim_idempotency("k1", "lab.write_record", "sha256:args")
    assert third.status == "hit"
    assert third.envelope["result"] == {"ok": True}


def test_idempotency_conflict_on_different_args(rt) -> None:
    rt.store.claim_idempotency("k1", "lab.write_record", "sha256:args-a")
    conflict = rt.store.claim_idempotency("k1", "lab.write_record", "sha256:args-b")
    assert conflict.status == "conflict"
    assert conflict.existing_args_digest == "sha256:args-a"


def test_idempotency_conflict_on_different_tool(rt) -> None:
    rt.store.claim_idempotency("k1", "lab.write_record", "sha256:args")
    conflict = rt.store.claim_idempotency("k1", "lab.export_report", "sha256:args")
    assert conflict.status == "conflict"
    assert conflict.existing_tool == "lab.write_record"


def test_store_envelope_requires_claim(rt) -> None:
    with pytest.raises(KeyError):
        rt.store.store_envelope("never-claimed", {"status": "committed"})


def test_approval_lifecycle(rt, task) -> None:
    call_id = rt.ids.new("tc")
    rt.store.record_tool_call(
        call_id,
        task_id=task,
        step=1,
        tool="lab.write_record",
        args_digest="sha256:a",
        verdict=Verdict.REQUIRE_APPROVAL,
        status=CallStatus.PENDING,
    )
    approval_id = rt.ids.new("ap")
    rt.store.create_approval(
        approval_id, tool_call_id=call_id, requester="reviewer-01", args_digest="sha256:a"
    )
    assert rt.store.get_approval(approval_id)["status"] == ApprovalStatus.PENDING.value
    rt.store.resolve_approval(
        approval_id, ApprovalStatus.APPROVED, approver="reviewer-02", reason="ok"
    )
    row = rt.store.get_approval(approval_id)
    assert row["status"] == ApprovalStatus.APPROVED.value
    assert row["approver"] == "reviewer-02"
    with pytest.raises(RuntimeError):
        rt.store.resolve_approval(approval_id, ApprovalStatus.REJECTED, approver="x")


def test_journal_rows_are_ordered(rt, task) -> None:
    rt.store.append_journal_row(task, 1, JournalPhase.BEGIN.value, "sha256:a")
    rt.store.append_journal_row(task, 1, JournalPhase.COMMIT.value, "sha256:b")
    rows = rt.store.journal_rows(task)
    assert [row["phase"] for row in rows] == ["begin", "commit"]
    assert rows[0]["id"] < rows[1]["id"]


def test_list_tool_calls_filters(rt, task) -> None:
    for name, status in (
        ("lab.read_doc", CallStatus.COMMITTED),
        ("lab.write_record", CallStatus.BLOCKED),
    ):
        call_id = rt.ids.new("tc")
        rt.store.record_tool_call(
            call_id,
            task_id=task,
            step=1,
            tool=name,
            args_digest="sha256:a",
            verdict=Verdict.ALLOW,
            status=status,
        )
    assert len(rt.store.list_tool_calls(task_id=task)) == 2
    assert [row["tool"] for row in rt.store.list_tool_calls(status=CallStatus.BLOCKED)] == [
        "lab.write_record"
    ]


def test_count_side_effect_executions(rt, task) -> None:
    call_id = rt.ids.new("tc")
    rt.store.record_tool_call(
        call_id,
        task_id=task,
        step=1,
        tool="lab.write_record",
        args_digest="sha256:a",
        verdict=Verdict.ALLOW,
        status=CallStatus.EXECUTED,
    )
    assert rt.store.count_side_effect_executions(task) == 0
    rt.store.update_tool_call(call_id, result_digest="sha256:res")
    assert rt.store.count_side_effect_executions(task) == 1


def test_error_kind_enum_is_persisted_as_value(rt, task) -> None:
    call_id = rt.ids.new("tc")
    rt.store.record_tool_call(
        call_id,
        task_id=task,
        step=1,
        tool="lab.read_doc",
        args_digest="sha256:a",
        verdict=Verdict.ALLOW,
        status=CallStatus.FAILED,
        error_kind=ErrorKind.TIMEOUT,
    )
    assert rt.store.get_tool_call(call_id)["error_kind"] == ErrorKind.TIMEOUT.value
