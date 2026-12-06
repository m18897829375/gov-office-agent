"""崩溃重放与 journal 语义测试（K/J 的核心验收）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from gov_harness.cli import build_runtime, make_ctx, run_replay
from gov_harness.journal import JournalPhase
from gov_harness.models import CallStatus, Clearance, SeqIdGen, SideEffect, Verdict, content_digest

from conftest import approve


def test_crash_then_replay_keeps_single_side_effect(tmp_path: Path) -> None:
    summary = run_replay(tmp_path / "replay")
    assert summary["child_returncode"] == 9
    assert summary["pending_before_replay"] == 1
    assert summary["resumed_calls"] == 1
    assert summary["effect_count_after_crash"] == 1
    assert summary["effect_count_after_replay"] == 1, "重放必须复用事实，不得再写一次"
    assert summary["duplicate_side_effects"] == 0
    assert summary["resumed_results"][0]["dedup_hit"] is True
    assert summary["audit_chain_ok"] is True


def test_resume_is_idempotent(tmp_path: Path) -> None:
    root = tmp_path / "replay-idem"
    summary = run_replay(root)
    assert summary["pending_before_replay"] == 1

    rt = build_runtime(root)
    plan = rt.journal.plan(
        rt.store.list_tool_calls()[0]["task_id"]
    )
    assert plan.pending_entries == ()
    resumed = rt.gateway.resume(plan.task_id)
    assert resumed == []
    rt.close()


def test_resume_skips_committed_calls(rt, task) -> None:
    ctx = make_ctx(rt, task, role="clerk", clearance=Clearance.PUBLIC)
    rt.gateway.invoke("lab.read_doc", {"doc_id": "d1"}, ctx)
    plan = rt.journal.plan(task)
    assert plan.pending_entries == ()
    assert rt.gateway.resume(task) == []


def test_resume_executes_when_effect_missing(rt, task) -> None:
    args = {"record_id": "r-missing", "text": "recovered"}
    args_digest = content_digest(args)
    key = f"{task}:r-missing"
    subject = make_ctx(rt, task, role="reviewer").subject
    rt.store.claim_idempotency(key, "lab.write_record", args_digest)
    call_id = rt.ids.new("tc")
    rt.store.record_tool_call(
        call_id,
        task_id=task,
        step=1,
        tool="lab.write_record",
        args_digest=args_digest,
        verdict=Verdict.REQUIRE_APPROVAL,
        status=CallStatus.CLAIMED,
    )
    rt.journal.record(
        task,
        1,
        JournalPhase.BEGIN,
        {
            "call_id": call_id,
            "tool": "lab.write_record",
            "args": args,
            "args_digest": args_digest,
            "idempotency_key": key,
            "subject": subject.to_dict(),
            "autonomy": "autonomous_with_audit",
            "session_id": "sess-recover",
            "model_id": "moe-a3b",
            "prompt_fingerprint": "",
            "trace_id": None,
            "approval_id": None,
        },
    )
    assert rt.world.record_count() == 0
    results = rt.gateway.resume(task)
    assert len(results) == 1
    assert results[0].ok is True
    assert rt.world.record_count() == 1
    assert rt.journal.plan(task).pending_entries == ()


def test_journal_plan_groups_by_call_id(rt, task) -> None:
    rt.journal.record(task, 1, JournalPhase.BEGIN, {"call_id": "a", "tool": "lab.read_doc"})
    rt.journal.record(task, 1, JournalPhase.BEGIN, {"call_id": "b", "tool": "lab.read_doc"})
    rt.journal.record(task, 1, JournalPhase.COMMIT, {"call_id": "a"})
    plan = rt.journal.plan(task)
    assert [entry.payload["call_id"] for entry in plan.pending_entries] == ["b"]
    assert plan.committed_steps == (1,)


def test_journal_payload_survives_db_reopen(tmp_path: Path) -> None:
    root = tmp_path / "journal-reopen"
    rt = build_runtime(root, ids=SeqIdGen())
    task_id = rt.ids.new("task")
    rt.store.create_task(task_id, "default", "u")
    rt.journal.record(task_id, 1, JournalPhase.BEGIN, {"call_id": "x", "tool": "lab.read_doc"})
    rt.close()

    reopened = build_runtime(root, ids=SeqIdGen())
    entries = reopened.journal.entries(task_id)
    assert len(entries) == 1
    assert entries[0].payload["call_id"] == "x"
    assert entries[0].digest.startswith("sha256:")
    reopened.close()


def test_journal_rejects_unknown_phase(rt, task) -> None:
    with pytest.raises(Exception):
        rt.journal.record(task, 1, "begin", {"call_id": "x"})  # type: ignore[arg-type]


def test_world_effect_is_the_source_of_truth(tmp_path: Path) -> None:
    """副作用计数以外部世界为准，不看审计/轨迹自述。"""
    summary = run_replay(tmp_path / "truth")
    assert summary["effect_count_after_crash"] == 1
    assert summary["effect_count_after_replay"] == 1
    assert summary["trajectory_records"] >= 1
