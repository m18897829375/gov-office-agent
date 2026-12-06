"""补偿执行（K 子系统，T21）：写类失败后"撤销副作用或转人工接管"。

设计取舍（写进 04 §4 的 durability boundary 语境）：
- **补偿只在网关进程内执行**，走注册表里的 `undo` 适配器，而不是让模型再发一次工具调用
  —— 模型可能不来、也可能被拒；补偿必须是**确定的本地动作**；
- 补偿的 `undo` 工具**不暴露给模型**（不进 `tools.yaml` / 策略），因此不由 L1/L2 插件裁决；
  它只接受网关根据原调用参数派生的参数（去掉 `_` 开头的测试注入键）；
- 补偿结果用 `compensation.applied` 审计（第 7 类事件），**不论成功、失败还是跳过都留痕**；
- `auto` 且补偿失败/无 undo → 进死信队列，交人接管；`manual`/`none` 不进死信（策略明确不自动撤销）。

端口说明：`Compensator` 是端口，`RegistryCompensator` 是 M3 实现；
若将来采用 DBOS/Temporal 的 saga 语义，只需换实现（T14 的 K 对比结论：当前规模不需要）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Protocol

from .models import Clock, Subject, ToolSpec
from .registry import AdapterContext, ToolAdapter, ToolRegistry


@dataclass(frozen=True)
class CompensationOutcome:
    """`status ∈ ok | failed | skipped`。"""

    status: str
    compensation_tool: str | None
    reason: str
    latency_ms: int = 0

    @property
    def is_ok(self) -> bool:
        return self.status == "ok"


class Compensator(Protocol):
    def compensate(
        self,
        *,
        spec: ToolSpec,
        args: Mapping[str, Any],
        task_id: str,
        step: int,
        call_id: str,
        subject: Subject,
        reason: str,
    ) -> CompensationOutcome: ...


class NullCompensator:
    """`compensate` 端口默认实现：什么都不做（保持 M1 行为）。"""

    def compensate(
        self,
        *,
        spec: ToolSpec,
        args: Mapping[str, Any],
        task_id: str,
        step: int,
        call_id: str,
        subject: Subject,
        reason: str,
    ) -> CompensationOutcome:
        return CompensationOutcome(
            status="skipped",
            compensation_tool=None,
            reason="compensator_disabled",
            latency_ms=0,
        )


def _clean_args(args: Mapping[str, Any]) -> dict[str, Any]:
    """去掉 `_` 开头的测试注入键：补偿只应收到业务参数。"""
    return {k: v for k, v in args.items() if not str(k).startswith("_")}


class RegistryCompensator:
    """按注册表的 `undo` 映射执行补偿，并用原工具的 `readback` 独立核对残留。"""

    def __init__(self, registry: ToolRegistry, clock: Clock) -> None:
        self._registry = registry
        self._clock = clock

    def compensate(
        self,
        *,
        spec: ToolSpec,
        args: Mapping[str, Any],
        task_id: str,
        step: int,
        call_id: str,
        subject: Subject,
        reason: str,
    ) -> CompensationOutcome:
        undo_name = self._registry.undo_for(spec.name)
        if undo_name is None:
            return CompensationOutcome(
                status="skipped",
                compensation_tool=None,
                reason="no_undo_tool",
                latency_ms=0,
            )
        item = self._registry.get(spec.name)
        if item is None:  # pragma: no cover - 调用方已从注册表取得 spec
            return CompensationOutcome("failed", undo_name, "original_tool_missing", 0)
        _, original_adapter = item
        try:
            _, undo_adapter = self._registry.require(undo_name)
        except KeyError:
            return CompensationOutcome("failed", undo_name, "undo_tool_not_registered", 0)

        clean = _clean_args(args)
        adapter_ctx = AdapterContext(task_id=task_id, step=step, call_id=call_id, subject=subject)
        began = self._clock.now()
        try:
            undo_adapter.execute(clean, adapter_ctx)
        except Exception as exc:  # noqa: BLE001 - 补偿失败一律转人工
            return CompensationOutcome(
                status="failed",
                compensation_tool=undo_name,
                reason=f"undo_error: {type(exc).__name__}: {exc}",
                latency_ms=int((self._clock.now() - began).total_seconds() * 1000),
            )
        try:
            residual = original_adapter.readback(clean)
        except Exception as exc:  # noqa: BLE001 - 读不回就不能声称已撤销
            return CompensationOutcome(
                status="failed",
                compensation_tool=undo_name,
                reason=f"undo_readback_error: {type(exc).__name__}: {exc}",
                latency_ms=int((self._clock.now() - began).total_seconds() * 1000),
            )
        latency_ms = int((self._clock.now() - began).total_seconds() * 1000)
        if residual not in (None, {}, [], ""):
            return CompensationOutcome(
                status="failed",
                compensation_tool=undo_name,
                reason="residual_side_effect",
                latency_ms=latency_ms,
            )
        return CompensationOutcome(
            status="ok",
            compensation_tool=undo_name,
            reason=f"compensated:{reason}",
            latency_ms=latency_ms,
        )
