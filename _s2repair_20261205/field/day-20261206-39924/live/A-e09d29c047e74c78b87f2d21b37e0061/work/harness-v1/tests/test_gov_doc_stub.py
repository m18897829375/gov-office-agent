"""真实工具样板适配器（`tools/adapters/gov_doc_stub.py`）的网关全流水线验收。

覆盖：
1. `ToolSpec` 12 字段契约；
2. 正常写：validate→decide→claim→execute→verify→commit + 审计/轨迹；
3. 幂等重放：同参两次 → 1 次真实副作用；复用 call_id 时 tool_calls 也只有 1 行；
4. verify 失败 → 补偿可执行（删除残留）+ 任务 blocked + 死信策略；
5. `_fake_success`（工具自报成功）被 readback 识破；
6. 崩溃恢复演练（`tools/crash_recovery_drill.py`）：TOOL_OUTCOME_UNKNOWN 记录、
   副作用 0 重复、状态一致。
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from conftest import approve, ctx_for
from gov_harness.models import SideEffect, ToolSpec
from gov_harness.registry import AdapterContext
from tools.adapters.gov_doc_stub import (
    GOV_DOC_CREATE,
    GOV_DOC_CREATE_SPEC,
    GOV_DOC_DELETE,
    build_stub_policy_document,
    build_stub_runtime,
    write_stub_policy,
)
from tools.crash_recovery_drill import TOOL_OUTCOME_UNKNOWN, run_drill


def _new_task(stub) -> str:
    task_id = stub.ids.new("task")
    stub.store.create_task(task_id, "default", "clerk-01")
    return task_id


def _args(doc_id: str = "doc-001", **extra):
    payload = {
        "doc_id": doc_id,
        "title": "关于开展冬季安全生产检查的通知",
        "body": "请各镇街于 12 月 10 日前完成自查并报送台账。",
        "issuing_agency": "县应急管理局",
    }
    payload.update(extra)
    return payload


@pytest.fixture()
def stub(tmp_path: Path):
    runtime = build_stub_runtime(tmp_path / "stub")
    yield runtime
    runtime.close()


# --------------------------------------------------------------------------
# 契约
# --------------------------------------------------------------------------
def test_toolspec_has_exactly_twelve_fields() -> None:
    names = [f.name for f in dataclasses.fields(ToolSpec)]
    assert names == [
        "name",
        "version",
        "schema",
        "side_effect",
        "idempotency_key",
        "network",
        "max_clearance",
        "timeout_ms",
        "result_budget_chars",
        "protocol",
        "verify_spec",
        "compensate",
    ]
    spec = GOV_DOC_CREATE_SPEC
    assert spec.name == GOV_DOC_CREATE
    assert spec.side_effect is SideEffect.WRITE
    assert spec.idempotency_key == "{task_id}:{args.doc_id}"
    assert spec.network is not None and spec.network.declared and not spec.network.needs_network
    assert spec.verify_spec is not None and spec.verify_spec["mode"] == "readback"
    assert spec.compensate == "auto"


def test_stub_policy_appends_rule_without_touching_repo_policy(tmp_path: Path) -> None:
    repo_policy = Path(__file__).resolve().parents[1] / "policy" / "policy.yaml"
    assert GOV_DOC_CREATE not in repo_policy.read_text(encoding="utf-8")

    doc = build_stub_policy_document(repo_policy)
    names = [rule["name"] for rule in doc["rules"]]
    assert names[:2] == ["deny-secret-any", "allow-read-doc"], "既有规则顺序不得改变"
    assert "approve-gov-doc-create" in names
    assert len(names) == len(set(names))

    a = write_stub_policy(tmp_path / "a.yaml", repo_policy)
    b = write_stub_policy(tmp_path / "b.yaml", repo_policy)
    assert a.read_bytes() == b.read_bytes(), "同一输入必须字节稳定"


# --------------------------------------------------------------------------
# 正常写 + 审计
# --------------------------------------------------------------------------
def test_full_pipeline_writes_once_and_commits(stub) -> None:
    task = _new_task(stub)
    ctx = ctx_for(stub, task, role="reviewer", approver=approve())
    result = stub.gateway.invoke(GOV_DOC_CREATE, _args(), ctx)

    assert result.ok is True
    assert result.dedup_hit is False
    assert result.blocked is False
    assert stub.gov_docs.count_docs() == 1
    assert stub.gov_docs.create_writes() == 1

    doc = stub.gov_docs.get_doc("doc-001")
    assert doc is not None and doc["issuing_agency"] == "县应急管理局"

    calls = stub.store.list_tool_calls(task_id=task)
    assert len(calls) == 1 and calls[0]["status"] == "committed"
    plan = stub.journal.plan(task)
    assert plan.pending_entries == ()
    assert plan.committed_steps == (1,)

    kinds = stub.audit.kinds(task_id=task)
    assert kinds == [
        "decision.made",
        "approval.requested",
        "approval.resolved",
        "tool.executed",
    ]
    assert stub.audit.verify_chain()[0] is True
    assert stub.trajectory.count() >= 1
    assert stub.metrics.snapshot()["duplicate_side_effects"] == 0


# --------------------------------------------------------------------------
# 幂等
# --------------------------------------------------------------------------
def test_idempotent_replay_reuses_fact_and_single_call_row(stub) -> None:
    task = _new_task(stub)
    ctx = ctx_for(stub, task, role="reviewer", approver=approve())
    first = stub.gateway.invoke(GOV_DOC_CREATE, _args("doc-idem"), ctx)
    assert first.ok and first.dedup_hit is False

    # 执行层重试复用同一 call_id（“一次调用一行”）
    second = stub.gateway.invoke(GOV_DOC_CREATE, _args("doc-idem"), ctx, call_id=first.tool_call_id)
    assert second.ok is True
    assert second.dedup_hit is True
    assert second.digest == first.digest

    assert stub.gov_docs.count_docs() == 1
    assert stub.gov_docs.create_writes() == 1, "重放不得再写一次"
    calls = stub.store.list_tool_calls(task_id=task)
    assert len(calls) == 1 and calls[0]["status"] == "committed"

    executed = [e for e in stub.audit.events() if e["kind"] == "tool.executed"]
    assert len(executed) == 2
    assert executed[-1]["fields"]["dedup_hit"] is True


def test_idempotent_replay_with_new_call_id_reuses_fact(stub) -> None:
    task = _new_task(stub)
    ctx = ctx_for(stub, task, role="reviewer", approver=approve())
    first = stub.gateway.invoke(GOV_DOC_CREATE, _args("doc-idem2"), ctx)
    second = stub.gateway.invoke(GOV_DOC_CREATE, _args("doc-idem2"), ctx)

    assert first.ok and second.ok and second.dedup_hit is True
    assert stub.gov_docs.create_writes() == 1, "幂等键必须挡住第二次执行"
    assert len(stub.store.list_tool_calls(task_id=task)) == 2, "两次 invoke = 两行调用（一次调用一行）"
    # 真正执行只发生 1 次（metrics 只统计非 dedup 提交）
    assert sum(stub.metrics.executions_per_key.values()) == 1


# --------------------------------------------------------------------------
# verify 失败 → 补偿
# --------------------------------------------------------------------------
def test_verify_failure_rolls_back_with_executable_compensation(stub) -> None:
    task = _new_task(stub)
    ctx = ctx_for(stub, task, role="reviewer", approver=approve())
    result = stub.gateway.invoke(GOV_DOC_CREATE, _args("doc-bad", _wrong_receipt=True), ctx)

    assert result.ok is False
    assert result.blocked is True
    assert (result.reason or "").startswith("verify_failed:receipt_mismatch")
    assert stub.gov_docs.get_doc("doc-bad") is None, "补偿必须真的删除残留"
    assert stub.gov_docs.create_writes() == 1, "确实写过一次，随后被撤销"
    assert stub.gov_docs.write_log()[-1] == {"doc_id": "doc-bad", "op": "delete"}
    assert stub.store.task_status(task) == "blocked"

    events = [e for e in stub.audit.events() if e["kind"] == "compensation.applied"]
    assert len(events) == 1
    fields = events[0]["fields"]
    assert fields["status"] == "ok"
    assert fields["compensation_tool"] == GOV_DOC_DELETE
    assert fields["trigger"].startswith("verify_failed:")
    assert stub.store.list_dead_letters() == []
    assert stub.audit.verify_chain()[0] is True


def test_compensate_is_directly_executable(stub) -> None:
    task = _new_task(stub)
    ctx = ctx_for(stub, task, role="reviewer", approver=approve())
    assert stub.gateway.invoke(GOV_DOC_CREATE, _args("doc-undo"), ctx).ok is True

    assert stub.registry.undo_for(GOV_DOC_CREATE) == GOV_DOC_DELETE
    adapter = stub.registry.require(GOV_DOC_DELETE)[1]
    outcome = adapter.execute(
        {"doc_id": "doc-undo"},
        AdapterContext(task_id=task, step=2, call_id="tc-manual-undo", subject=ctx.subject),
    )
    assert outcome == {"doc_id": "doc-undo", "deleted": 1}
    assert stub.gov_docs.get_doc("doc-undo") is None
    assert adapter.readback({"doc_id": "doc-undo"}) is None


def test_fake_success_is_detected_by_readback(stub) -> None:
    """工具自报成功、实际未落库 → verify 必须失败，且无残留可补偿。"""
    task = _new_task(stub)
    ctx = ctx_for(stub, task, role="reviewer", approver=approve())
    result = stub.gateway.invoke(GOV_DOC_CREATE, _args("doc-fake", _fake_success=True), ctx)

    assert result.ok is False and result.blocked is True
    assert (result.reason or "").startswith("verify_failed:")
    assert stub.gov_docs.count_docs() == 0
    assert stub.gov_docs.create_writes() == 0
    fields = [e for e in stub.audit.events() if e["kind"] == "compensation.applied"][-1]["fields"]
    assert fields["status"] == "ok"  # 撤销是 no-op（本来就没写）
    assert stub.store.task_status(task) == "blocked"


# --------------------------------------------------------------------------
# 崩溃恢复
# --------------------------------------------------------------------------
def test_crash_after_write_resume_has_no_duplicate_and_records_unknown(tmp_path: Path) -> None:
    summary = run_drill(tmp_path / "crash-drill")

    assert summary["ok"] is True, summary.get("problems")
    assert summary["child_returncode"] == 9
    assert summary["journal_pending_before_resume"] == 1
    assert summary["tool_outcome_unknown_count"] == 1
    assert summary["tool_outcome_unknown_records"][0]["outcome"] == TOOL_OUTCOME_UNKNOWN
    assert summary["tool_outcome_unknown_records"][0]["envelope_status"] == "claimed"

    assert summary["effects_after_crash"] == 1
    assert summary["effects_after_resume"] == 1
    assert summary["create_writes_after_resume"] == 1
    assert summary["duplicate_side_effects"] == 0
    assert summary["resumed_calls"] == 1
    assert summary["resumed_results"][0] == {
        "ok": True,
        "dedup_hit": True,
        "blocked": False,
        "error_kind": None,
        "reason": None,
    }

    assert summary["journal_pending_after_resume"] == 0
    assert summary["tool_call_status_after_resume"] == "committed"
    assert summary["tool_calls_after_resume"] == 1
    assert summary["envelope_status_after_resume"] == "committed"
    assert summary["task_status"] == "running"
    assert summary["doc_matches_expected"] is True
    assert summary["audit_chain_ok"] is True

    ledger = Path(summary["recovery_ledger"])
    rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) == 1
    assert rows[0]["outcome"] == TOOL_OUTCOME_UNKNOWN
    assert rows[0]["tool"] == GOV_DOC_CREATE
    assert rows[0]["call_id"]
