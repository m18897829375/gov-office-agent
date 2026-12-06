"""补偿执行（T21）：auto 成功/失败/no-undo、manual/none、触发点与审计。

覆盖矩阵：
- 写类 verify 失败（有残留）→ 自动撤销 → 任务 blocked、审计 ok、无死信；
- 写类执行超时 → 同样进入补偿路径；
- auto 但无 undo → 死信 + blocked；
- auto 且 undo 失败 / 撤销后仍有残留 → 死信 + blocked；
- manual / none → 只审计 skipped、不进死信、仍 blocked；
- 读类失败 → **不**进入补偿路径。
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Mapping

import pytest

from conftest import approve, ctx_for
from gov_harness.models import (
    Clearance,
    NetworkDecl,
    Protocol_,
    SideEffect,
    ToolSpec,
    content_digest,
)
from gov_harness.registry import AdapterContext, RegistrationError


class _FailingUndo:
    def execute(self, args: Mapping[str, Any], ctx: AdapterContext) -> Any:
        raise RuntimeError("undo backend down")

    def readback(self, args: Mapping[str, Any]) -> Any:
        return None


class _NoopUndo:
    """假装撤销：什么都不删，readback 仍能读到残留。"""

    def execute(self, args: Mapping[str, Any], ctx: AdapterContext) -> Any:
        return {"deleted": 0}

    def readback(self, args: Mapping[str, Any]) -> Any:
        return None


def _undo_spec(name: str) -> ToolSpec:
    return ToolSpec(
        name=name,
        version="1.0.0",
        schema={
            "type": "object",
            "properties": {"record_id": {"type": "string"}, "text": {"type": "string"}},
            "required": ["record_id"],
            "additionalProperties": False,
        },
        side_effect=SideEffect.WRITE,
        idempotency_key="{task_id}:undo:{args.record_id}",
        network=NetworkDecl.no_egress(),
        max_clearance=Clearance.INTERNAL,
        timeout_ms=1000,
        result_budget_chars=1000,
        protocol=Protocol_.BUILTIN,
        verify_spec=None,
        compensate="none",
    )


def _write_spec(rt, **changes) -> ToolSpec:
    spec, _ = rt.registry.require("lab.write_record")
    return replace(spec, **changes)


def _compensation_events(rt) -> list[dict]:
    return [e for e in rt.audit.events() if e["kind"] == "compensation.applied"]


def test_auto_compensation_removes_residual_and_blocks(rt, task) -> None:
    ctx = ctx_for(rt, task, approver=approve())
    result = rt.gateway.invoke(
        "lab.write_record",
        {"record_id": "r1", "text": "hello", "_wrong_receipt": True},
        ctx,
    )

    assert result.blocked is True
    assert (result.reason or "").startswith("verify_failed:receipt_mismatch")
    assert rt.world.record_count() == 0, "补偿必须把残留记录删掉"
    assert rt.store.task_status(task) == "blocked"
    assert rt.store.list_dead_letters() == []

    events = _compensation_events(rt)
    assert len(events) == 1
    fields = events[0]["fields"]
    assert fields["status"] == "ok"
    assert fields["compensation_tool"] == "lab.delete_record"
    assert fields["trigger"].startswith("verify_failed:")
    assert fields["dead_letter_id"] is None


def test_write_execution_timeout_triggers_compensation(rt, task) -> None:
    rt.registry.update_spec("lab.write_record", _write_spec(rt, timeout_ms=50))
    ctx = ctx_for(rt, task, approver=approve())
    result = rt.gateway.invoke(
        "lab.write_record",
        {"record_id": "r-timeout", "text": "x", "_simulate": "timeout"},
        ctx,
    )

    assert result.ok is False
    assert result.error_kind.value == "timeout"
    fields = _compensation_events(rt)[-1]["fields"]
    assert fields["trigger"] == "execution_failed:timeout"
    assert fields["status"] == "ok"
    # 超时但未落库：撤销是 no-op，readback 无残留
    assert rt.world.record_count() == 0
    assert rt.store.list_dead_letters() == []


def test_auto_without_undo_enqueues_dead_letter(rt, task) -> None:
    spec = replace(rt.registry.require("lab.export_report")[0], compensate="auto")
    ctx = ctx_for(rt, task)
    outcome = rt.gateway._compensate_and_block(
        spec=spec,
        args={"report_id": "rep-1"},
        args_digest=content_digest({"report_id": "rep-1"}),
        ctx=ctx,
        call_id="tc-test",
        trigger="verify_failed:x",
    )

    assert outcome.status == "skipped"
    assert outcome.reason == "no_undo_tool"
    dead = rt.store.list_dead_letters()
    assert len(dead) == 1 and dead[0]["tool"] == spec.name
    assert rt.store.task_status(task) == "blocked"
    fields = _compensation_events(rt)[-1]["fields"]
    assert fields["dead_letter_id"] == dead[0]["id"]


def test_undo_failure_enqueues_dead_letter(rt, task) -> None:
    rt.registry.register(_undo_spec("lab.undo_boom"), _FailingUndo())
    rt.registry.register_undo("lab.write_record", "lab.undo_boom")
    ctx = ctx_for(rt, task, approver=approve())
    result = rt.gateway.invoke(
        "lab.write_record", {"record_id": "r2", "text": "x", "_wrong_receipt": True}, ctx
    )

    assert result.blocked is True
    assert rt.world.record_count() == 1, "撤销失败时残留必须保留给人工处理"
    dead = rt.store.list_dead_letters()
    assert len(dead) == 1
    assert "undo_error" in dead[0]["reason"]
    fields = _compensation_events(rt)[-1]["fields"]
    assert fields["status"] == "failed"
    assert fields["compensation_tool"] == "lab.undo_boom"


def test_residual_after_undo_is_failed(rt, task) -> None:
    rt.registry.register(_undo_spec("lab.undo_noop"), _NoopUndo())
    rt.registry.register_undo("lab.write_record", "lab.undo_noop")
    ctx = ctx_for(rt, task, approver=approve())
    rt.gateway.invoke(
        "lab.write_record", {"record_id": "r3", "text": "x", "_wrong_receipt": True}, ctx
    )

    assert rt.world.record_count() == 1, "撤销是假的，读回仍应有残留"
    fields = _compensation_events(rt)[-1]["fields"]
    assert fields["status"] == "failed"
    assert "residual_side_effect" in fields["reason"]
    assert len(rt.store.list_dead_letters()) == 1


@pytest.mark.parametrize("compensate", ["manual", "none"])
def test_manual_and_none_skip_without_dead_letter(rt, task, compensate: str) -> None:
    spec = _write_spec(rt, compensate=compensate)
    ctx = ctx_for(rt, task)
    outcome = rt.gateway._compensate_and_block(
        spec=spec,
        args={"record_id": "r4", "text": "x"},
        args_digest=content_digest({"record_id": "r4"}),
        ctx=ctx,
        call_id="tc-test",
        trigger="verify_failed:x",
    )

    assert outcome.status == "skipped"
    assert outcome.reason == f"policy:{compensate}"
    assert rt.store.list_dead_letters() == [], f"{compensate} 不应自动进死信"
    assert rt.store.task_status(task) == "blocked"
    assert _compensation_events(rt)[-1]["fields"]["status"] == "skipped"


def test_read_failure_does_not_compensate(rt, task) -> None:
    ctx = ctx_for(rt, task)
    result = rt.gateway.invoke("lab.read_doc", {"doc_id": "d1", "_simulate": "error"}, ctx)

    assert result.ok is False
    assert "compensation.applied" not in rt.audit.kinds()
    assert rt.store.list_dead_letters() == []


def test_successful_write_does_not_compensate(rt, task) -> None:
    ctx = ctx_for(rt, task, approver=approve())
    result = rt.gateway.invoke("lab.write_record", {"record_id": "r5", "text": "ok"}, ctx)

    assert result.ok is True
    assert "compensation.applied" not in rt.audit.kinds()
    assert rt.world.record_count() == 1


def test_register_undo_validations(rt) -> None:
    with pytest.raises(RegistrationError):
        rt.registry.register_undo("lab.nope", "lab.delete_record")
    with pytest.raises(RegistrationError):
        rt.registry.register_undo("lab.write_record", "lab.write_record")


def test_undo_for_requires_registered_undo_tool(rt) -> None:
    rt.registry.register_undo("lab.write_record", "lab.ghost_undo")
    assert rt.registry.undo_for("lab.write_record") is None
    assert rt.registry.undo_for("lab.read_doc") is None


def test_compensator_disabled_by_default_outside_runtime(rt, task) -> None:
    """NullCompensator 是端口默认值：显式构造的网关不会自动撤销。"""
    from gov_harness.gateway import build_gateway

    gateway = build_gateway(
        policy=rt.policy,
        audit=rt.audit,
        store=rt.store,
        journal=rt.journal,
        registry=rt.registry,
        metrics=rt.metrics,
        trajectory=rt.trajectory,
        clock=rt.clock,
        ids=rt.ids,
    )
    spec = _write_spec(rt)
    ctx = ctx_for(rt, task)
    outcome = gateway._compensate_and_block(
        spec=spec,
        args={"record_id": "r6", "text": "x"},
        args_digest=content_digest({"record_id": "r6"}),
        ctx=ctx,
        call_id="tc-null",
        trigger="verify_failed:x",
    )
    assert outcome.status == "skipped"
    assert outcome.reason == "compensator_disabled"
    # auto + 未补偿成功 → 死信
    assert len(rt.store.list_dead_letters()) == 1
