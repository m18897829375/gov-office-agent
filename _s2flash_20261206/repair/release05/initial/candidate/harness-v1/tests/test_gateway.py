"""网关六步管线测试（B/F/J 的 M1 行为契约）。"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
import yaml

from gov_harness.cli import build_runtime, make_ctx
from gov_harness.models import (
    ApprovalStatus,
    Autonomy,
    CallStatus,
    Clearance,
    ErrorKind,
    NetworkDecl,
    Protocol_,
    SeqIdGen,
    SideEffect,
    TaskStatus,
    ToolSpec,
    Verdict,
)
from gov_harness.registry import (
    RegistrationError,
    ToolRegistry,
    WriteRecordAdapter,
)

from conftest import approve, reject


# ---------------------------------------------------------------- 夹具与工具


def custom_runtime(tmp_path: Path, clock, rules, *, autonomy="approve_writes", egress=(), max_attempts=2):
    document = {
        "version": 1,
        "name": "test-policy",
        "autonomy_default": autonomy,
        "egress": {"allowlist": list(egress)},
        "rules": rules,
        "defaults": {"verdict": "deny", "reason": "no_matching_rule"},
    }
    policy_path = tmp_path / "policy-test.yaml"
    policy_path.write_text(yaml.safe_dump(document, allow_unicode=True), encoding="utf-8")
    return build_runtime(
        tmp_path / "rt-custom",
        clock=clock,
        ids=SeqIdGen(),
        policy_path=policy_path,
        max_attempts=max_attempts,
    )


def read_spec(name="test.read", *, network=None, timeout_ms=1000, budget=4000, schema=None):
    return ToolSpec(
        name=name,
        version="1.0.0",
        schema=schema or {"type": "object", "additionalProperties": True},
        side_effect=SideEffect.NONE,
        idempotency_key=None,
        network=network if network is not None else NetworkDecl.no_egress(),
        max_clearance=Clearance.INTERNAL,
        timeout_ms=timeout_ms,
        result_budget_chars=budget,
        protocol=Protocol_.BUILTIN,
    )


def write_spec(name="test.write", *, verify=True):
    return ToolSpec(
        name=name,
        version="1.0.0",
        schema={"type": "object", "additionalProperties": True},
        side_effect=SideEffect.WRITE,
        idempotency_key="{task_id}:{args.record_id}",
        network=NetworkDecl.no_egress(),
        max_clearance=Clearance.INTERNAL,
        timeout_ms=1000,
        result_budget_chars=200,
        protocol=Protocol_.BUILTIN,
        verify_spec={"mode": "readback"} if verify else None,
    )


class SlowAdapter:
    def execute(self, args, ctx):
        time.sleep(1.0)
        return {"slow": True}

    def readback(self, args):
        return {"slow": True}


class EchoAdapter:
    def __init__(self, payload="x" * 100):
        self.payload = payload

    def execute(self, args, ctx):
        return self.payload

    def readback(self, args):
        return self.payload


class BoomAdapter:
    def execute(self, args, ctx):
        raise RuntimeError("boom")

    def readback(self, args):
        return None


# ---------------------------------------------------------------- 正常与拒绝路径


def test_allow_read_commits(rt, task) -> None:
    ctx = make_ctx(rt, task, role="clerk", clearance=Clearance.PUBLIC)
    result = rt.gateway.invoke("lab.read_doc", {"doc_id": "d1"}, ctx)
    assert result.ok is True
    assert result.verdict is Verdict.ALLOW
    assert result.digest.startswith("sha256:")
    assert result.tokens > 0
    row = rt.store.get_tool_call(result.tool_call_id)
    assert row["status"] == CallStatus.COMMITTED.value
    assert rt.audit.kinds() == ["decision.made", "tool.executed"]


def test_unknown_tool_denied_with_audit_first(rt, task) -> None:
    ctx = make_ctx(rt, task, role="clerk", clearance=Clearance.PUBLIC)
    result = rt.gateway.invoke("nope.missing", {}, ctx)
    assert result.ok is False
    assert result.verdict is Verdict.DENY
    assert result.reason == "registry:missing:unregistered_tool"
    assert rt.audit.kinds() == ["decision.made"]
    assert rt.store.get_tool_call(result.tool_call_id)["status"] == CallStatus.DENIED.value


def test_schema_invalid_denied(rt, task) -> None:
    ctx = make_ctx(rt, task, role="clerk", clearance=Clearance.PUBLIC)
    result = rt.gateway.invoke("lab.read_doc", {}, ctx)
    assert result.ok is False
    assert result.reason == "validate:schema:invalid_args"
    assert rt.world.record_count() == 0


def test_egress_not_allowed(rt, task) -> None:
    ctx = make_ctx(rt, task, role="admin", clearance=Clearance.SENSITIVE)
    result = rt.gateway.invoke("lab.export_report", {"report_id": "rep-1"}, ctx)
    assert result.ok is False
    assert "egress_not_allowed" in (result.reason or "")
    assert "external.example.com" in (result.reason or "")


def test_egress_undeclared(tmp_path: Path, clock) -> None:
    rt = custom_runtime(
        tmp_path,
        clock,
        [{"name": "allow", "tool": "test.read", "verdict": "allow"}],
        egress=(),
    )
    rt.gateway.register(read_spec(network=NetworkDecl(declared=False)), EchoAdapter())
    task_id = rt.ids.new("task")
    rt.store.create_task(task_id, "default", "u")
    result = rt.gateway.invoke("test.read", {}, make_ctx(rt, task_id))
    assert result.reason == "validate:egress:egress_undeclared"
    rt.close()


def test_clearance_insufficient(rt, task) -> None:
    ctx = make_ctx(rt, task, role="reviewer", clearance=Clearance.PUBLIC)
    result = rt.gateway.invoke("lab.write_record", {"record_id": "r1", "text": "t"}, ctx)
    assert result.ok is False
    assert (result.reason or "").startswith("validate:clearance:clearance_insufficient")
    assert rt.world.record_count() == 0


def test_policy_default_deny_for_clerk_write(rt, task) -> None:
    ctx = make_ctx(rt, task, role="clerk")
    result = rt.gateway.invoke("lab.write_record", {"record_id": "r1", "text": "t"}, ctx)
    assert result.ok is False
    assert result.reason == "default:no_matching_rule"
    assert rt.world.record_count() == 0


def test_autonomy_read_only_denies_write(rt, task) -> None:
    ctx = make_ctx(rt, task, role="reviewer", autonomy=Autonomy.READ_ONLY, approver=approve())
    result = rt.gateway.invoke("lab.write_record", {"record_id": "r1", "text": "t"}, ctx)
    assert result.ok is False
    assert "autonomy:read_only" in (result.reason or "")
    assert rt.world.record_count() == 0


def test_autonomy_approve_writes_escalates_allow(tmp_path: Path, clock) -> None:
    rt = custom_runtime(
        tmp_path,
        clock,
        [{"name": "allow-write", "tool": "test.write", "verdict": "allow", "required_role": "reviewer"}],
        autonomy="approve_writes",
    )
    adapter = WriteRecordAdapter(rt.world)
    rt.gateway.register(write_spec(), adapter)
    task_id = rt.ids.new("task")
    rt.store.create_task(task_id, "default", "u")
    result = rt.gateway.invoke(
        "test.write",
        {"record_id": "r-esc", "text": "t"},
        make_ctx(rt, task_id, role="reviewer", approver=approve()),
    )
    assert result.ok is True
    assert result.verdict is Verdict.REQUIRE_APPROVAL
    assert rt.world.record_count() == 1
    rt.close()


# ---------------------------------------------------------------- 审批


def test_approval_approved_commits(rt, task) -> None:
    ctx = make_ctx(rt, task, role="reviewer", approver=approve())
    result = rt.gateway.invoke("lab.write_record", {"record_id": "r-ok", "text": "hello"}, ctx)
    assert result.ok is True
    assert result.approval_id is not None
    approval = rt.store.get_approval(result.approval_id)
    assert approval["status"] == ApprovalStatus.APPROVED.value
    assert rt.audit.kinds() == [
        "decision.made",
        "approval.requested",
        "approval.resolved",
        "tool.executed",
    ]
    assert rt.world.record_count() == 1


def test_approval_rejected_does_not_block(rt, task) -> None:
    ctx = make_ctx(rt, task, role="reviewer", approver=reject())
    result = rt.gateway.invoke("lab.write_record", {"record_id": "r-no", "text": "hello"}, ctx)
    assert result.ok is False
    assert result.reason == "approval_rejected"
    assert result.blocked is False
    assert rt.store.task_status(task) == TaskStatus.RUNNING.value
    assert rt.world.record_count() == 0
    assert rt.audit.kinds()[-1] == "approval.resolved"


def test_approval_expired_blocks_task(rt, task) -> None:
    ctx = make_ctx(rt, task, role="reviewer", approver=None)
    result = rt.gateway.invoke("lab.write_record", {"record_id": "r-exp", "text": "hello"}, ctx)
    assert result.ok is False
    assert result.blocked is True
    assert result.reason == "approval_expired"
    assert rt.store.task_status(task) == TaskStatus.BLOCKED.value
    assert rt.store.get_tool_call(result.tool_call_id)["status"] == CallStatus.BLOCKED.value
    approval = rt.store.get_approval(result.approval_id)
    assert approval["status"] == ApprovalStatus.EXPIRED.value
    assert rt.world.record_count() == 0


# ---------------------------------------------------------------- 幂等


def test_idempotent_reuse_skips_second_execution(rt, task) -> None:
    ctx = make_ctx(rt, task, role="reviewer", approver=approve())
    args = {"record_id": "r-idem", "text": "once"}
    first = rt.gateway.invoke("lab.write_record", args, ctx)
    second = rt.gateway.invoke("lab.write_record", args, ctx)
    assert first.ok and second.ok
    assert second.dedup_hit is True
    assert rt.world.record_count() == 1
    assert rt.metrics.snapshot()["dedup_hits"] == 1
    assert rt.metrics.snapshot()["duplicate_side_effects"] == 0


def test_idempotency_conflict_on_changed_args(rt, task) -> None:
    ctx = make_ctx(rt, task, role="reviewer", approver=approve())
    rt.gateway.invoke("lab.write_record", {"record_id": "r-c", "text": "a"}, ctx)
    result = rt.gateway.invoke("lab.write_record", {"record_id": "r-c", "text": "b"}, ctx)
    assert result.ok is False
    assert (result.reason or "").startswith("idempotency_conflict")
    assert rt.world.record_count() == 1


# ---------------------------------------------------------------- 事实验证


def test_verify_failure_blocks_task(rt, task) -> None:
    ctx = make_ctx(rt, task, role="reviewer", approver=approve())
    result = rt.gateway.invoke(
        "lab.write_record",
        {"record_id": "r-fake", "text": "pretend", "_fake_success": True},
        ctx,
    )
    assert result.ok is False
    assert result.blocked is True
    assert (result.reason or "").startswith("verify_failed")
    assert rt.store.task_status(task) == TaskStatus.BLOCKED.value
    assert rt.store.get_tool_call(result.tool_call_id)["status"] == CallStatus.BLOCKED.value
    assert "verify.failed" in rt.audit.kinds()
    assert rt.metrics.snapshot()["verify_failures"] == 1
    assert rt.world.record_count() == 0


def test_verify_requires_manual_without_verify_spec(tmp_path: Path, clock) -> None:
    rt = custom_runtime(
        tmp_path,
        clock,
        [{"name": "allow", "tool": "test.write", "verdict": "allow"}],
        autonomy="autonomous_with_audit",
    )
    rt.gateway.register(write_spec(verify=False), WriteRecordAdapter(rt.world))
    task_id = rt.ids.new("task")
    rt.store.create_task(task_id, "default", "u")
    result = rt.gateway.invoke(
        "test.write", {"record_id": "r-manual", "text": "t"}, make_ctx(rt, task_id)
    )
    assert result.blocked is True
    assert "manual_verification_required" in (result.reason or "")
    rt.close()


# ---------------------------------------------------------------- 失败与重试


def test_timeout_classified_quickly(tmp_path: Path, clock) -> None:
    rt = custom_runtime(
        tmp_path,
        clock,
        [{"name": "allow", "tool": "test.slow", "verdict": "allow"}],
        max_attempts=1,
    )
    rt.gateway.register(read_spec("test.slow", timeout_ms=100), SlowAdapter())
    task_id = rt.ids.new("task")
    rt.store.create_task(task_id, "default", "u")
    began = time.monotonic()
    result = rt.gateway.invoke("test.slow", {}, make_ctx(rt, task_id))
    elapsed = time.monotonic() - began
    assert result.ok is False
    assert result.error_kind is ErrorKind.TIMEOUT
    assert elapsed < 0.9
    assert "tool.failed" in rt.audit.kinds()
    rt.close()


def test_transient_upstream_is_retried(rt, task) -> None:
    ctx = make_ctx(rt, task, role="clerk")
    result = rt.gateway.invoke(
        "lab.search_docs", {"q": "政务", "top_k": 3, "_simulate": "upstream_once"}, ctx
    )
    assert result.ok is True
    assert rt.metrics.snapshot()["retry_rate"] > 0
    assert rt.audit.kinds().count("tool.failed") == 1


def test_non_retryable_error_not_retried(tmp_path: Path, clock) -> None:
    rt = custom_runtime(
        tmp_path,
        clock,
        [{"name": "allow", "tool": "test.boom", "verdict": "allow"}],
        max_attempts=2,
    )
    rt.gateway.register(read_spec("test.boom"), BoomAdapter())
    task_id = rt.ids.new("task")
    rt.store.create_task(task_id, "default", "u")
    result = rt.gateway.invoke("test.boom", {}, make_ctx(rt, task_id))
    assert result.error_kind is ErrorKind.NON_RETRYABLE
    assert rt.metrics.snapshot()["retry_rate"] == 0.0
    rt.close()


# ---------------------------------------------------------------- 结果预算与注册


def test_result_truncated_to_budget(tmp_path: Path, clock) -> None:
    rt = custom_runtime(
        tmp_path,
        clock,
        [{"name": "allow", "tool": "test.echo", "verdict": "allow"}],
    )
    rt.gateway.register(read_spec("test.echo", budget=10), EchoAdapter("y" * 100))
    task_id = rt.ids.new("task")
    rt.store.create_task(task_id, "default", "u")
    result = rt.gateway.invoke("test.echo", {}, make_ctx(rt, task_id))
    assert result.ok is True
    assert isinstance(result.output, dict)
    assert result.output["truncated"] is True
    assert len(result.output["preview"]) == 10
    assert result.output["full_chars"] == 100
    rt.close()


def test_write_spec_without_idempotency_key_rejected() -> None:
    with pytest.raises(ValueError):
        ToolSpec(
            name="test.bad",
            version="1",
            schema={"type": "object"},
            side_effect=SideEffect.WRITE,
            idempotency_key=None,
            network=NetworkDecl.no_egress(),
            max_clearance=Clearance.INTERNAL,
            timeout_ms=100,
            result_budget_chars=10,
            protocol=Protocol_.BUILTIN,
        )


def test_registry_rejects_duplicate_name(rt) -> None:
    with pytest.raises(RegistrationError):
        rt.gateway.register(read_spec("lab.read_doc"), EchoAdapter())


def test_registry_rejects_unknown_protocol() -> None:
    with pytest.raises(ValueError):
        ToolSpec(
            name="test.proto",
            version="1",
            schema={},
            side_effect=SideEffect.NONE,
            idempotency_key=None,
            network=NetworkDecl.no_egress(),
            max_clearance=Clearance.PUBLIC,
            timeout_ms=100,
            result_budget_chars=10,
            protocol="mcp",  # type: ignore[arg-type]
        )


# ---------------------------------------------------------------- 轨迹与审计闭合


def test_every_call_emits_one_trajectory_record(rt, task) -> None:
    allow_ctx = make_ctx(rt, task, role="clerk", clearance=Clearance.PUBLIC)
    deny_ctx = make_ctx(rt, task, role="clerk")
    rt.gateway.invoke("lab.read_doc", {"doc_id": "d1"}, allow_ctx)
    rt.gateway.invoke("lab.write_record", {"record_id": "r1", "text": "t"}, deny_ctx)
    records = rt.trajectory.read_all()
    assert len(records) == 2
    assert [row["verdict"] for row in records] == ["allow", "deny"]


def test_audit_chain_intact_after_mixed_paths(rt, task) -> None:
    rt.gateway.invoke(
        "lab.read_doc", {"doc_id": "d1"}, make_ctx(rt, task, role="clerk", clearance=Clearance.PUBLIC)
    )
    rt.gateway.invoke(
        "lab.write_record",
        {"record_id": "r-ok", "text": "t"},
        make_ctx(rt, task, role="reviewer", approver=approve()),
    )
    rt.gateway.invoke(
        "lab.write_record",
        {"record_id": "r-fake", "text": "t", "_fake_success": True},
        make_ctx(rt, task, role="reviewer", approver=approve()),
    )
    assert rt.audit.verify_chain() == (True, None)
    assert rt.audit.kinds().count("verify.failed") == 1


def test_call_row_records_verdict_and_approval(rt, task) -> None:
    result = rt.gateway.invoke(
        "lab.write_record",
        {"record_id": "r-row", "text": "t"},
        make_ctx(rt, task, role="reviewer", approver=approve()),
    )
    row = rt.store.get_tool_call(result.tool_call_id)
    assert row["verdict"] == Verdict.REQUIRE_APPROVAL.value
    assert row["approval_id"] == result.approval_id
