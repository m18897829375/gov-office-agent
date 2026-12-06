"""事实层（J 子系统）：receipt/verify。

核心原则：**工具自报成功不算成功**。写类工具执行后必须由独立读回复核；
无法自动核对（`verify_spec is None`）时一律判人工，按 fail-closed 处理。

M1 只实现本地 `ReceiptVerifier`；J 的对比实验（T-09：自研 verify / DBOS / Temporal）
结束前不引入外部实现，`Verifier` 是端口。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Protocol

from .models import ToolSpec, content_digest


class AdapterReadback(Protocol):
    def readback(self, args: Mapping[str, Any]) -> Any: ...


@dataclass(frozen=True)
class VerifyOutcome:
    ok: bool
    expected_digest: str | None
    actual_digest: str | None
    reason: str
    escalate_to: str | None = None


class Verifier:
    """端口：`ReceiptVerifier` 为 M1 实现。"""

    def verify(
        self, spec: ToolSpec, args: Mapping[str, Any], output: Any, adapter: AdapterReadback
    ) -> VerifyOutcome:
        raise NotImplementedError


class ReceiptVerifier(Verifier):
    """独立读回复核：把 adapter.readback(args) 与执行输出做内容摘要比对。"""

    def verify(
        self, spec: ToolSpec, args: Mapping[str, Any], output: Any, adapter: AdapterReadback
    ) -> VerifyOutcome:
        if spec.verify_spec is None:
            return VerifyOutcome(
                ok=False,
                expected_digest=None,
                actual_digest=content_digest(output) if output is not None else None,
                reason="manual_verification_required",
                escalate_to="human",
            )
        try:
            observed = adapter.readback(args)
        except Exception as exc:  # noqa: BLE001 - 读回失败一律按未核实处理
            return VerifyOutcome(
                ok=False,
                expected_digest=None,
                actual_digest=None,
                reason=f"readback_failed: {type(exc).__name__}: {exc}",
                escalate_to="human",
            )
        expected = content_digest(observed)
        actual = content_digest(output)
        if expected != actual:
            return VerifyOutcome(
                ok=False,
                expected_digest=expected,
                actual_digest=actual,
                reason="receipt_mismatch",
                escalate_to="human",
            )
        return VerifyOutcome(ok=True, expected_digest=expected, actual_digest=actual, reason="verified")
