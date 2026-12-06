"""工具网关（B 子系统）：六步管线 + 审批 + 幂等 + 事实核对 + 提交。

管线（顺序固定，任一拒绝先落审计再返回）：
`validate → decide → claim → execute → verify → commit`

设计裁决：
- D2：策略走 `PolicyEngine` 端口（M1 内置 YAML 参考实现，未锁 OPA/Casbin）；
- D3：耐久走 `JournalStore` 端口（M1 内置 SQLite，未引 DBOS/Temporal）；
- D4：工具用 Python 适配器 + `ToolSpec`（未引 FastMCP）；
- 重放：先独立核对（readback），核实即提交、**不再执行**——保证副作用恰好一次。
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from jsonschema import Draft202012Validator

from .compensate import CompensationOutcome, Compensator, NullCompensator
from .fact import ReceiptVerifier, VerifyOutcome, Verifier
from .journal import JournalStore, SqliteJournalStore
from .metrics import Metrics
from .models import (
    ApprovalStatus,
    AuditKind,
    Autonomy,
    CallResult,
    CallStatus,
    CLEARANCE_RANK,
    Clearance,
    Clock,
    Decision,
    ErrorKind,
    IdGen,
    JournalPhase,
    NetworkDecl,
    Protocol_,
    RETRYABLE_KINDS,
    SideEffect,
    Subject,
    TaskStatus,
    ToolSpec,
    TrajectoryRecord,
    Verdict,
    content_digest,
    render_idempotency_key,
)
from .policy import PolicyEngine, apply_autonomy
from .registry import (
    AdapterContext,
    RegistrationError,
    ToolAdapter,
    ToolNeedsHuman,
    ToolRegistry,
    ToolTimeoutError,
)
from .state import StateStore
from .trajectory import TrajectoryWriter


@dataclass(frozen=True)
class ApprovalRequest:
    approval_id: str
    tool_call_id: str
    task_id: str
    step: int
    tool: str
    args_digest: str
    requester: str
    required_role: str | None


@dataclass(frozen=True)
class ApprovalOutcome:
    status: ApprovalStatus
    approver: str | None = None
    reason: str | None = None


ApprovalProvider = Callable[[ApprovalRequest], ApprovalOutcome]


@dataclass
class InvokeContext:
    task_id: str
    step: int
    session_id: str
    subject: Subject
    autonomy: Autonomy | None = None
    model_id: str = "moe-a3b"
    prompt_fingerprint: str = ""
    trace_id: str | None = None
    approver: ApprovalProvider | None = None


class ToolGateway:
    def __init__(
        self,
        *,
        policy: PolicyEngine,
        audit: Any,
        store: StateStore,
        journal: JournalStore,
        registry: ToolRegistry,
        metrics: Metrics,
        trajectory: TrajectoryWriter,
        clock: Clock,
        ids: IdGen,
        verifier: Verifier | None = None,
        compensator: Compensator | None = None,
        max_attempts: int = 2,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        self._policy = policy
        self._audit = audit
        self._store = store
        self._journal = journal
        self._registry = registry
        self._metrics = metrics
        self._trajectory = trajectory
        self._clock = clock
        self._ids = ids
        self._verifier = verifier or ReceiptVerifier()
        self._compensator = compensator or NullCompensator()
        self._max_attempts = max_attempts

    # ------------------------------------------------------------------
    # 注册
    # ------------------------------------------------------------------
    def register(self, spec: ToolSpec, adapter: ToolAdapter) -> None:
        try:
            self._registry.register(spec, adapter)
        except RegistrationError:
            raise
        except ValueError as exc:  # ToolSpec 自校验失败
            raise RegistrationError(str(exc)) from exc

    # ------------------------------------------------------------------
    # 公开入口
    # ------------------------------------------------------------------
    def validate_call(
        self, tool: str, args: Mapping[str, Any], ctx: InvokeContext
    ) -> Decision | None:
        """公开预检：与 `invoke` 的 validate 阶段同语义，**不写库、不发审计、不执行**。

        返回 `None` 表示通过；返回 `Decision` 表示被拒（verdict 恒为 deny）。
        M6-b：对外 API 不再调用私有的 `_validate`。
        """
        payload = dict(args)
        fp = self._policy.fingerprint
        item = self._registry.get(tool)
        if item is None:
            return Decision(
                verdict=Verdict.DENY,
                reason="unregistered_tool",
                matched_rule="registry:missing",
                policy_fingerprint=fp,
            )
        spec, _adapter = item
        return self._validate(spec, payload, ctx, fp)

    def _open_call_row(
        self,
        call_id: str,
        *,
        tool: str,
        args_digest: str,
        ctx: InvokeContext,
        verdict: Verdict,
        reuse: bool,
        approval_id: str | None = None,
    ) -> None:
        """建/开一次调用的 `tool_calls` 行；`reuse=True` 时**复用既有行**（一次调用一行）。"""
        if not reuse:
            self._store.record_tool_call(
                call_id,
                task_id=ctx.task_id,
                step=ctx.step,
                tool=tool,
                args_digest=args_digest,
                verdict=verdict,
                status=CallStatus.PENDING,
                approval_id=approval_id,
            )
            return
        row = self._store.get_tool_call(call_id)
        if row is None:
            raise ValueError(f"call_id to reuse does not exist: {call_id}")
        if row["task_id"] != ctx.task_id or row["tool"] != tool or row["args_digest"] != args_digest:
            raise ValueError(
                "call_id reuse mismatch: "
                f"expected ({ctx.task_id}, {tool}, {args_digest}), "
                f"got ({row['task_id']}, {row['tool']}, {row['args_digest']})"
            )
        self._store.update_tool_call(
            call_id,
            verdict=verdict,
            status=CallStatus.PENDING,
            error_kind=None,
            approval_id=approval_id,
        )

    def invoke(
        self,
        tool: str,
        args: Mapping[str, Any],
        ctx: InvokeContext,
        *,
        pre_approved: bool = False,
        call_id: str | None = None,
        approval_id: str | None = None,
    ) -> CallResult:
        """执行一次工具调用。

        两个 M6-b 执行位（默认关闭，行为不变）：
        - `pre_approved=True`：审批已由调用方完成 → 跳过 `apply_autonomy` 的二次升权；
          `decision.made` 照常落审计，`reason` 以 `pre_approved` 开头。
        - `call_id`：复用既有 `tool_calls` 行（"一次调用一行"），不再新建行。
        - `approval_id`：随行记录与审计引用（审批执行时由调用方传入）。
        """
        payload = dict(args)
        args_digest = content_digest(payload)
        reuse = call_id is not None
        call_id = call_id or self._ids.new("tc")
        fp = self._policy.fingerprint
        item = self._registry.get(tool)

        if item is None:
            decision = Decision(
                verdict=Verdict.DENY,
                reason="unregistered_tool",
                matched_rule="registry:missing",
                policy_fingerprint=fp,
            )
            self._open_call_row(
                call_id,
                tool=tool,
                args_digest=args_digest,
                ctx=ctx,
                verdict=decision.verdict,
                reuse=reuse,
                approval_id=approval_id,
            )
            return self._deny(call_id, tool, args_digest, ctx, decision, spec=None)

        spec, adapter = item
        invalid = self._validate(spec, payload, ctx, fp)
        if invalid is not None:
            self._open_call_row(
                call_id,
                tool=tool,
                args_digest=args_digest,
                ctx=ctx,
                verdict=invalid.verdict,
                reuse=reuse,
                approval_id=approval_id,
            )
            return self._deny(call_id, tool, args_digest, ctx, invalid, spec=spec, adapter=adapter)

        raw = self._policy.decide(ctx.subject, spec, payload)
        if pre_approved:
            # 人已批准：不再过 apply_autonomy（否则写类会被再升一级、产生第二张审批单）。
            if raw.verdict is Verdict.REQUIRE_APPROVAL:
                if approval_id is None:
                    # fail-closed：策略要求审批时，"预批准"执行位必须带上审批单号，
                    # 否则等于一个无需留痕的旁路。
                    raise ValueError(
                        "pre_approved=True requires approval_id when the policy verdict is require_approval"
                    )
                approval = self._store.get_approval(approval_id)
                if approval is None:
                    raise ValueError(f"pre_approved approval not found: {approval_id}")
                if approval.get("status") != ApprovalStatus.APPROVED.value:
                    raise ValueError(
                        f"pre_approved approval is not approved: {approval_id} "
                        f"status={approval.get('status')}"
                    )
                if approval.get("args_digest") != args_digest:
                    raise ValueError(
                        f"pre_approved approval args_digest mismatch: {approval_id}"
                    )
                decision = Decision(
                    verdict=Verdict.ALLOW,
                    reason=f"pre_approved:{raw.reason}",
                    matched_rule=raw.matched_rule,
                    policy_fingerprint=raw.policy_fingerprint,
                    required_role=raw.required_role,
                    autonomy_applied=False,
                )
            else:
                decision = raw
        else:
            autonomy = ctx.autonomy or self._policy.autonomy_default
            decision = apply_autonomy(raw, spec, autonomy)

        # 先建/开调用行（审批单需要 tool_call_id）
        self._open_call_row(
            call_id,
            tool=tool,
            args_digest=args_digest,
            ctx=ctx,
            verdict=decision.verdict,
            reuse=reuse,
            approval_id=approval_id,
        )
        self._audit.append(
            AuditKind.DECISION_MADE,
            task_id=ctx.task_id,
            tool=tool,
            verdict=decision.verdict.value,
            reason=decision.reason,
            matched_rule=decision.matched_rule,
            policy_fingerprint=decision.policy_fingerprint,
            # P1-02：身份注入贯通到审计——每次裁决都能回答"哪个租户/谁/什么参数"
            tenant_id=ctx.subject.tenant_id,
            args_digest=args_digest,
            subject=ctx.subject.to_dict(),
        )

        if decision.verdict is Verdict.DENY:
            return self._deny(
                call_id,
                tool,
                args_digest,
                ctx,
                decision,
                spec=spec,
                adapter=adapter,
                log_decision=False,  # 上面已记过 decision.made
            )

        effective_approval = approval_id
        if decision.verdict is Verdict.REQUIRE_APPROVAL:
            outcome, effective_approval, expired = self._request_approval(
                call_id, spec, args_digest, ctx, decision
            )
            if outcome.status is ApprovalStatus.REJECTED:
                self._store.update_tool_call(
                    call_id,
                    status=CallStatus.DENIED,
                    ended_at=self._clock.now(),
                    approval_id=effective_approval,
                )
                self._emit_trajectory(
                    spec=spec,
                    ctx=ctx,
                    args_digest=args_digest,
                    verdict=Verdict.REQUIRE_APPROVAL,
                    result_digest=None,
                    approval_id=effective_approval,
                    latency_ms=0,
                    tokens=0,
                    dedup_hit=False,
                    error_kind=None,
                )
                self._metrics.record_call(
                    task_id=ctx.task_id,
                    tool=tool,
                    verdict=decision.verdict,
                    is_write=spec.is_write,
                    error_kind=None,
                    dedup_hit=False,
                )
                return CallResult(
                    tool_call_id=call_id,
                    ok=False,
                    verdict=Verdict.REQUIRE_APPROVAL,
                    approval_id=effective_approval,
                    reason="approval_rejected",
                )
            if outcome.status is ApprovalStatus.EXPIRED or expired:
                return self._expire(call_id, spec, args_digest, ctx, effective_approval)

        return self._claim_and_run(
            spec=spec,
            adapter=adapter,
            args=payload,
            args_digest=args_digest,
            ctx=ctx,
            call_id=call_id,
            decision=decision,
            approval_id=effective_approval,
        )

    # ------------------------------------------------------------------
    # 六步：validate
    # ------------------------------------------------------------------
    def _validate(
        self, spec: ToolSpec, args: Mapping[str, Any], ctx: InvokeContext, fp: str
    ) -> Decision | None:
        if not Draft202012Validator(spec.schema).is_valid(dict(args)):
            return Decision(Verdict.DENY, "invalid_args", "validate:schema", fp)
        network: NetworkDecl | None = spec.network
        if network is None or not network.declared:
            return Decision(Verdict.DENY, "egress_undeclared", "validate:egress", fp)
        illegal = [d for d in network.domains if d not in self._policy.egress_allowlist]
        if illegal:
            return Decision(
                Verdict.DENY,
                f"egress_not_allowed:{','.join(sorted(illegal))}",
                "validate:egress",
                fp,
            )
        if CLEARANCE_RANK[ctx.subject.clearance] < CLEARANCE_RANK[spec.max_clearance]:
            return Decision(
                Verdict.DENY,
                f"clearance_insufficient:{spec.max_clearance.value}",
                "validate:clearance",
                fp,
            )
        return None

    # ------------------------------------------------------------------
    # 审批
    # ------------------------------------------------------------------
    def _request_approval(
        self,
        call_id: str,
        spec: ToolSpec,
        args_digest: str,
        ctx: InvokeContext,
        decision: Decision,
    ) -> tuple[ApprovalOutcome, str, bool]:
        approval_id = self._ids.new("ap")
        self._store.create_approval(
            approval_id,
            tool_call_id=call_id,
            requester=ctx.subject.user_id,
            args_digest=args_digest,
        )
        self._audit.append(
            AuditKind.APPROVAL_REQUESTED,
            task_id=ctx.task_id,
            tool=spec.name,
            approval_id=approval_id,
            tool_call_id=call_id,
            args_digest=args_digest,
            requester=ctx.subject.user_id,
            required_role=decision.required_role,
        )
        request = ApprovalRequest(
            approval_id=approval_id,
            tool_call_id=call_id,
            task_id=ctx.task_id,
            step=ctx.step,
            tool=spec.name,
            args_digest=args_digest,
            requester=ctx.subject.user_id,
            required_role=decision.required_role,
        )
        if ctx.approver is None:
            outcome = ApprovalOutcome(ApprovalStatus.EXPIRED, approver=None, reason="no_approver")
        else:
            outcome = ctx.approver(request)
        decided_at = self._clock.now()
        self._store.resolve_approval(
            approval_id,
            outcome.status,
            approver=outcome.approver,
            reason=outcome.reason,
            decided_at=decided_at,
        )
        self._audit.append(
            AuditKind.APPROVAL_RESOLVED,
            task_id=ctx.task_id,
            tool=spec.name,
            approval_id=approval_id,
            status=outcome.status.value,
            approver=outcome.approver,
            decided_at=decided_at.isoformat(),
            reason=outcome.reason,
        )
        self._metrics.record_approval(0.0)
        return outcome, approval_id, outcome.status is ApprovalStatus.EXPIRED

    # ------------------------------------------------------------------
    # 六步：claim → execute → verify → commit
    # ------------------------------------------------------------------
    def _claim_and_run(
        self,
        *,
        spec: ToolSpec,
        adapter: ToolAdapter,
        args: Mapping[str, Any],
        args_digest: str,
        ctx: InvokeContext,
        call_id: str,
        decision: Decision,
        approval_id: str | None,
    ) -> CallResult:
        key: str | None = None
        if spec.idempotency_key:
            try:
                key = render_idempotency_key(
                    spec.idempotency_key, task_id=ctx.task_id, step=ctx.step, args=args
                )
            except KeyError as exc:
                return self._fail(
                    call_id, spec, ctx, args_digest, ErrorKind.NON_RETRYABLE, str(exc), approval_id
                )

        if key is not None:
            claim = self._store.claim_idempotency(key, spec.name, args_digest)
            if claim.is_conflict:
                self._store.update_tool_call(
                    call_id, status=CallStatus.FAILED, ended_at=self._clock.now()
                )
                self._audit.append(
                    AuditKind.TOOL_FAILED,
                    task_id=ctx.task_id,
                    tool=spec.name,
                    tool_call_id=call_id,
                    error_kind=ErrorKind.NON_RETRYABLE.value,
                    retryable=False,
                    attempt=0,
                )
                self._emit_trajectory(
                    spec=spec,
                    ctx=ctx,
                    args_digest=args_digest,
                    verdict=decision.verdict,
                    result_digest=None,
                    approval_id=approval_id,
                    latency_ms=0,
                    tokens=0,
                    dedup_hit=False,
                    error_kind=ErrorKind.NON_RETRYABLE,
                )
                self._metrics.record_call(
                    task_id=ctx.task_id,
                    tool=spec.name,
                    verdict=decision.verdict,
                    is_write=spec.is_write,
                    error_kind=ErrorKind.NON_RETRYABLE,
                    dedup_hit=False,
                )
                return CallResult(
                    tool_call_id=call_id,
                    ok=False,
                    verdict=decision.verdict,
                    error_kind=ErrorKind.NON_RETRYABLE,
                    approval_id=approval_id,
                    reason=f"idempotency_conflict: key={key}",
                )
            if claim.is_hit:
                envelope = claim.envelope or {}
                output = envelope.get("result")
                digest = envelope.get("result_digest")
                self._store.update_tool_call(
                    call_id,
                    status=CallStatus.COMMITTED,
                    ended_at=self._clock.now(),
                    result_digest=digest,
                    tokens=0,
                    approval_id=approval_id,
                )
                self._audit.append(
                    AuditKind.TOOL_EXECUTED,
                    task_id=ctx.task_id,
                    tool=spec.name,
                    tool_call_id=call_id,
                    latency_ms=0,
                    result_digest=digest,
                    dedup_hit=True,
                    tokens=0,
                )
                self._emit_trajectory(
                    spec=spec,
                    ctx=ctx,
                    args_digest=args_digest,
                    verdict=decision.verdict,
                    result_digest=digest,
                    approval_id=approval_id,
                    latency_ms=0,
                    tokens=0,
                    dedup_hit=True,
                    error_kind=None,
                )
                self._metrics.record_call(
                    task_id=ctx.task_id,
                    tool=spec.name,
                    verdict=decision.verdict,
                    is_write=spec.is_write,
                    error_kind=None,
                    dedup_hit=True,
                )
                return CallResult(
                    tool_call_id=call_id,
                    ok=True,
                    verdict=decision.verdict,
                    output=output,
                    digest=digest,
                    dedup_hit=True,
                    approval_id=approval_id,
                )
            if claim.status == "inflight":
                # 上一轮执行留下了未提交的幂等记录：先独立核对，核实即提交
                observed = self._readback(adapter, args)
                if observed is not None:
                    return self._commit(
                        spec=spec,
                        adapter=adapter,
                        args=args,
                        args_digest=args_digest,
                        ctx=ctx,
                        call_id=call_id,
                        key=key,
                        output=observed,
                        latency_ms=0,
                        tokens=0,
                        dedup_hit=True,
                        approval_id=approval_id,
                        decision=decision,
                        verify_outcome=VerifyOutcome(
                            ok=True,
                            expected_digest=content_digest(observed),
                            actual_digest=content_digest(observed),
                            reason="recovered_by_readback",
                        ),
                    )

        return self._execute_loop(
            spec=spec,
            adapter=adapter,
            args=args,
            args_digest=args_digest,
            ctx=ctx,
            call_id=call_id,
            key=key,
            approval_id=approval_id,
            decision=decision,
        )

    def _execute_loop(
        self,
        *,
        spec: ToolSpec,
        adapter: ToolAdapter,
        args: Mapping[str, Any],
        args_digest: str,
        ctx: InvokeContext,
        call_id: str,
        key: str | None,
        approval_id: str | None,
        decision: Decision,
    ) -> CallResult:
        # 提交点之前先落 begin（重放依据）
        self._journal.record(
            ctx.task_id,
            ctx.step,
            JournalPhase.BEGIN,
            {
                "call_id": call_id,
                "tool": spec.name,
                "args": dict(args),
                "args_digest": args_digest,
                "idempotency_key": key,
                "subject": ctx.subject.to_dict(),
                "autonomy": (ctx.autonomy or self._policy.autonomy_default).value,
                "session_id": ctx.session_id,
                "model_id": ctx.model_id,
                "prompt_fingerprint": ctx.prompt_fingerprint,
                "trace_id": ctx.trace_id,
                "approval_id": approval_id,
            },
        )
        attempt = 0
        last_error: ErrorKind | None = None
        while attempt < self._max_attempts:
            attempt += 1
            began = self._clock.now()
            try:
                output = self._execute_with_timeout(adapter, args, ctx, spec.timeout_ms)
            except ToolTimeoutError:
                last_error = ErrorKind.TIMEOUT
            except ToolNeedsHuman as exc:
                last_error = ErrorKind.NEEDS_HUMAN
                self._note(exc)
            except ConnectionError:
                last_error = ErrorKind.UPSTREAM_UNAVAILABLE
            except ValueError:
                last_error = ErrorKind.NON_RETRYABLE
            except Exception:  # noqa: BLE001 - 未知异常按不可重试
                last_error = ErrorKind.NON_RETRYABLE
            else:
                latency_ms = int((self._clock.now() - began).total_seconds() * 1000)
                tokens = self._tokens(adapter, output)
                return self._after_execute(
                    spec=spec,
                    adapter=adapter,
                    args=args,
                    args_digest=args_digest,
                    ctx=ctx,
                    call_id=call_id,
                    key=key,
                    output=output,
                    latency_ms=latency_ms,
                    tokens=tokens,
                    approval_id=approval_id,
                    decision=decision,
                    attempt=attempt,
                )

            retryable = last_error in RETRYABLE_KINDS
            self._audit.append(
                AuditKind.TOOL_FAILED,
                task_id=ctx.task_id,
                tool=spec.name,
                tool_call_id=call_id,
                error_kind=last_error.value if last_error else "unknown",
                retryable=retryable,
                attempt=attempt,
            )
            # 写类工具不盲目重试（可能已产生副作用）：留给重放按幂等键核对
            if not retryable or spec.is_write or attempt >= self._max_attempts:
                break
            self._metrics.record_retry()
            self._store.update_tool_call(call_id, error_kind=last_error)

        self._store.update_tool_call(
            call_id,
            status=CallStatus.FAILED,
            error_kind=last_error,
            ended_at=self._clock.now(),
        )
        # T21：写类执行失败（超时/上游不可用）也可能已产生副作用 → 撤销或转人工
        self._compensate_and_block(
            spec=spec,
            args=args,
            args_digest=args_digest,
            ctx=ctx,
            call_id=call_id,
            trigger=f"execution_failed:{last_error.value if last_error else 'unknown'}",
        )
        self._emit_trajectory(
            spec=spec,
            ctx=ctx,
            args_digest=args_digest,
            verdict=decision.verdict,
            result_digest=None,
            approval_id=approval_id,
            latency_ms=0,
            tokens=0,
            dedup_hit=False,
            error_kind=last_error,
            attempt=attempt,
        )
        self._metrics.record_call(
            task_id=ctx.task_id,
            tool=spec.name,
            verdict=decision.verdict,
            is_write=spec.is_write,
            error_kind=last_error,
            dedup_hit=False,
        )
        return CallResult(
            tool_call_id=call_id,
            ok=False,
            verdict=decision.verdict,
            error_kind=last_error,
            approval_id=approval_id,
            attempts=attempt,
            reason="execution_failed",
        )

    def _after_execute(
        self,
        *,
        spec: ToolSpec,
        adapter: ToolAdapter,
        args: Mapping[str, Any],
        args_digest: str,
        ctx: InvokeContext,
        call_id: str,
        key: str | None,
        output: Any,
        latency_ms: int,
        tokens: int,
        approval_id: str | None,
        decision: Decision,
        attempt: int = 1,
    ) -> CallResult:
        if spec.is_write:
            outcome = self._verifier.verify(spec, args, output, adapter)  # type: ignore[arg-type]
            if not outcome.ok:
                return self._verify_failed(
                    spec=spec,
                    args=args,
                    ctx=ctx,
                    args_digest=args_digest,
                    call_id=call_id,
                    key=key,
                    output=output,
                    outcome=outcome,
                    approval_id=approval_id,
                    decision=decision,
                    attempt=attempt,
                )
        else:
            outcome = VerifyOutcome(ok=True, expected_digest=None, actual_digest=None, reason="read_only")
        return self._commit(
            spec=spec,
            adapter=adapter,
            args=args,
            args_digest=args_digest,
            ctx=ctx,
            call_id=call_id,
            key=key,
            output=output,
            latency_ms=latency_ms,
            tokens=tokens,
            dedup_hit=False,
            approval_id=approval_id,
            decision=decision,
            verify_outcome=outcome,
            attempt=attempt,
        )

    def _commit(
        self,
        *,
        spec: ToolSpec,
        adapter: ToolAdapter,
        args: Mapping[str, Any],
        args_digest: str,
        ctx: InvokeContext,
        call_id: str,
        key: str | None,
        output: Any,
        latency_ms: int,
        tokens: int,
        dedup_hit: bool,
        approval_id: str | None,
        decision: Decision,
        verify_outcome: VerifyOutcome,
        attempt: int = 1,
    ) -> CallResult:
        digest = content_digest(output)
        if key is not None:
            self._store.store_envelope(
                key,
                {
                    "status": "committed",
                    "tool": spec.name,
                    "args_digest": args_digest,
                    "result": output,
                    "result_digest": digest,
                    "updated_at": self._clock.now().isoformat(),
                },
            )
        self._store.update_tool_call(
            call_id,
            status=CallStatus.COMMITTED,
            result_digest=digest,
            tokens=tokens,
            ended_at=self._clock.now(),
            approval_id=approval_id,
        )
        self._journal.record(
            ctx.task_id,
            ctx.step,
            JournalPhase.COMMIT,
            {"call_id": call_id, "tool": spec.name, "idempotency_key": key, "result_digest": digest},
        )
        self._audit.append(
            AuditKind.TOOL_EXECUTED,
            task_id=ctx.task_id,
            tool=spec.name,
            tool_call_id=call_id,
            latency_ms=latency_ms,
            result_digest=digest,
            dedup_hit=dedup_hit,
            tokens=tokens,
        )
        self._emit_trajectory(
            spec=spec,
            ctx=ctx,
            args_digest=args_digest,
            verdict=decision.verdict,
            result_digest=digest,
            approval_id=approval_id,
            latency_ms=latency_ms,
            tokens=tokens,
            dedup_hit=dedup_hit,
            error_kind=None,
            attempt=attempt,
        )
        self._metrics.record_call(
            task_id=ctx.task_id,
            tool=spec.name,
            verdict=decision.verdict,
            is_write=spec.is_write,
            error_kind=None,
            dedup_hit=dedup_hit,
        )
        if key is not None and not dedup_hit:
            self._metrics.record_execution(key)
        return CallResult(
            tool_call_id=call_id,
            ok=True,
            verdict=decision.verdict,
            output=self._truncate(output, spec.result_budget_chars),
            digest=digest,
            latency_ms=latency_ms,
            tokens=tokens,
            dedup_hit=dedup_hit,
            approval_id=approval_id,
        )

    # ------------------------------------------------------------------
    # 补偿（T21）：写类失败/校验不一致后的"撤销或转人工"
    # ------------------------------------------------------------------
    def _compensate_and_block(
        self,
        *,
        spec: ToolSpec,
        args: Mapping[str, Any],
        args_digest: str,
        ctx: InvokeContext,
        call_id: str,
        trigger: str,
    ) -> CompensationOutcome | None:
        """统一处理：补偿 → 审计 `compensation.applied` → 死信（仅 auto 失败）→ 任务 blocked。

        返回 None 表示"非写类，未进入补偿路径"。
        """
        if not spec.is_write:
            return None
        outcome = self._compensator.compensate(
            spec=spec,
            args=args,
            task_id=ctx.task_id,
            step=ctx.step,
            call_id=call_id,
            subject=ctx.subject,
            reason=trigger,
        )
        if spec.compensate != "auto":
            # manual / none：策略明确不自动撤销，只留痕并转人工
            outcome = CompensationOutcome(
                status="skipped",
                compensation_tool=None,
                reason=f"policy:{spec.compensate}",
                latency_ms=0,
            )
        dead_letter_id: str | None = None
        if spec.compensate == "auto" and outcome.status != "ok":
            dead_letter_id = self._store.enqueue_dead_letter(
                task_id=ctx.task_id,
                step=ctx.step,
                tool=spec.name,
                reason=f"{trigger}|compensation:{outcome.reason}",
                payload_digest=args_digest,
            )
        self._store.set_task_status(ctx.task_id, TaskStatus.BLOCKED)
        self._audit.append(
            AuditKind.COMPENSATION_APPLIED,
            task_id=ctx.task_id,
            tool=spec.name,
            tool_call_id=call_id,
            status=outcome.status,
            reason=outcome.reason,
            compensation_tool=outcome.compensation_tool,
            latency_ms=outcome.latency_ms,
            trigger=trigger,
            dead_letter_id=dead_letter_id,
        )
        return outcome

    def _verify_failed(
        self,
        *,
        spec: ToolSpec,
        ctx: InvokeContext,
        args: Mapping[str, Any],
        args_digest: str,
        call_id: str,
        key: str | None,
        output: Any,
        outcome: VerifyOutcome,
        approval_id: str | None,
        decision: Decision,
        attempt: int = 1,
    ) -> CallResult:
        if key is not None:
            self._store.store_envelope(
                key,
                {
                    "status": "executed",
                    "tool": spec.name,
                    "args_digest": args_digest,
                    "result": output,
                    "result_digest": content_digest(output),
                    "updated_at": self._clock.now().isoformat(),
                },
            )
        self._store.set_task_status(ctx.task_id, TaskStatus.BLOCKED)
        self._store.update_tool_call(
            call_id,
            status=CallStatus.BLOCKED,
            error_kind=ErrorKind.NEEDS_HUMAN,
            ended_at=self._clock.now(),
            approval_id=approval_id,
        )
        self._audit.append(
            AuditKind.VERIFY_FAILED,
            task_id=ctx.task_id,
            tool=spec.name,
            tool_call_id=call_id,
            expected_digest=outcome.expected_digest,
            actual_digest=outcome.actual_digest,
            escalate_to=outcome.escalate_to or "human",
        )
        self._metrics.record_verify_failure()
        self._metrics.record_call(
            task_id=ctx.task_id,
            tool=spec.name,
            verdict=decision.verdict,
            is_write=spec.is_write,
            error_kind=ErrorKind.NEEDS_HUMAN,
            dedup_hit=False,
        )
        self._emit_trajectory(
            spec=spec,
            ctx=ctx,
            args_digest=args_digest,
            verdict=decision.verdict,
            result_digest=None,
            approval_id=approval_id,
            latency_ms=0,
            tokens=0,
            dedup_hit=False,
            error_kind=ErrorKind.NEEDS_HUMAN,
            attempt=attempt,
        )
        # T21：写类校验不一致 → 撤销或转人工（读类直接返回 None）
        self._compensate_and_block(
            spec=spec,
            args=args,
            args_digest=args_digest,
            ctx=ctx,
            call_id=call_id,
            trigger=f"verify_failed:{outcome.reason}",
        )
        return CallResult(
            tool_call_id=call_id,
            ok=False,
            verdict=decision.verdict,
            output=output,
            error_kind=ErrorKind.NEEDS_HUMAN,
            approval_id=approval_id,
            blocked=True,
            reason=f"verify_failed:{outcome.reason}",
        )

    # ------------------------------------------------------------------
    # 重放：按 journal 的 pending 项恢复
    # ------------------------------------------------------------------
    def resume(self, task_id: str, *, approver: ApprovalProvider | None = None) -> list[CallResult]:
        plan = self._journal.plan(task_id)
        results: list[CallResult] = []
        for entry in plan.pending_entries:
            payload = dict(entry.payload)
            tool = str(payload["tool"])
            spec, adapter = self._registry.require(tool)
            subject_raw = payload.get("subject") or {}
            subject = Subject(
                user_id=str(subject_raw.get("user_id", "unknown")),
                tenant_id=str(subject_raw.get("tenant_id", "default")),
                roles=frozenset(subject_raw.get("roles") or ()),
                clearance=Clearance(str(subject_raw.get("clearance", "internal"))),
            )
            ctx = InvokeContext(
                task_id=task_id,
                step=int(entry.step),
                session_id=str(payload.get("session_id", "")),
                subject=subject,
                autonomy=Autonomy(str(payload.get("autonomy", self._policy.autonomy_default.value))),
                model_id=str(payload.get("model_id", "moe-a3b")),
                prompt_fingerprint=str(payload.get("prompt_fingerprint", "")),
                trace_id=payload.get("trace_id"),
                approver=approver,
            )
            results.append(
                self._resume_one(entry, spec, adapter, payload, ctx)
            )
        return results

    def _resume_one(
        self,
        entry: Any,
        spec: ToolSpec,
        adapter: ToolAdapter,
        payload: Mapping[str, Any],
        ctx: InvokeContext,
    ) -> CallResult:
        call_id = str(payload["call_id"])
        args = dict(payload.get("args") or {})
        args_digest = str(payload.get("args_digest") or content_digest(args))
        key = payload.get("idempotency_key")
        decision = Decision(
            verdict=Verdict.ALLOW,
            reason="resume",
            matched_rule="journal:pending",
            policy_fingerprint=self._policy.fingerprint,
        )
        if key is not None:
            envelope = self._store.get_envelope(str(key))
            if envelope and envelope.get("status") == "committed":
                return self._commit(
                    spec=spec,
                    adapter=adapter,
                    args=args,
                    args_digest=args_digest,
                    ctx=ctx,
                    call_id=call_id,
                    key=str(key),
                    output=envelope.get("result"),
                    latency_ms=0,
                    tokens=0,
                    dedup_hit=True,
                    approval_id=payload.get("approval_id"),
                    decision=decision,
                    verify_outcome=VerifyOutcome(True, None, None, "already_committed"),
                )
            if envelope and envelope.get("status") in {"claimed", "executed"}:
                observed = self._readback(adapter, args)
                if observed is not None:
                    return self._commit(
                        spec=spec,
                        adapter=adapter,
                        args=args,
                        args_digest=args_digest,
                        ctx=ctx,
                        call_id=call_id,
                        key=str(key),
                        output=observed,
                        latency_ms=0,
                        tokens=0,
                        dedup_hit=True,
                        approval_id=payload.get("approval_id"),
                        decision=decision,
                        verify_outcome=VerifyOutcome(
                            True,
                            content_digest(observed),
                            content_digest(observed),
                            "recovered_by_readback",
                        ),
                    )
        return self._execute_loop(
            spec=spec,
            adapter=adapter,
            args=args,
            args_digest=args_digest,
            ctx=ctx,
            call_id=call_id,
            key=str(key) if key is not None else None,
            approval_id=payload.get("approval_id"),
            decision=decision,
        )

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    def _deny(
        self,
        call_id: str,
        tool: str,
        args_digest: str,
        ctx: InvokeContext,
        decision: Decision,
        *,
        spec: ToolSpec | None,
        adapter: ToolAdapter | None = None,
        log_decision: bool = True,
    ) -> CallResult:
        if log_decision:
            self._audit.append(
                AuditKind.DECISION_MADE,
                task_id=ctx.task_id,
                tool=tool,
                verdict=decision.verdict.value,
                reason=decision.reason,
                matched_rule=decision.matched_rule,
                policy_fingerprint=decision.policy_fingerprint,
                tenant_id=ctx.subject.tenant_id,
                args_digest=args_digest,
                subject=ctx.subject.to_dict(),
            )
        self._store.update_tool_call(
            call_id, status=CallStatus.DENIED, ended_at=self._clock.now()
        )
        self._emit_trajectory(
            spec=spec,
            ctx=ctx,
            args_digest=args_digest,
            verdict=decision.verdict,
            result_digest=None,
            approval_id=None,
            latency_ms=0,
            tokens=0,
            dedup_hit=False,
            error_kind=None,
            tool_name=tool,
        )
        self._metrics.record_call(
            task_id=ctx.task_id,
            tool=tool,
            verdict=decision.verdict,
            is_write=bool(spec and spec.is_write),
            error_kind=None,
            dedup_hit=False,
        )
        return CallResult(
            tool_call_id=call_id,
            ok=False,
            verdict=Verdict.DENY,
            reason=f"{decision.matched_rule}:{decision.reason}",
        )

    def _expire(
        self,
        call_id: str,
        spec: ToolSpec,
        args_digest: str,
        ctx: InvokeContext,
        approval_id: str | None,
    ) -> CallResult:
        self._store.set_task_status(ctx.task_id, TaskStatus.BLOCKED)
        self._store.update_tool_call(
            call_id,
            status=CallStatus.BLOCKED,
            error_kind=ErrorKind.NEEDS_HUMAN,
            ended_at=self._clock.now(),
            approval_id=approval_id,
        )
        self._emit_trajectory(
            spec=spec,
            ctx=ctx,
            args_digest=args_digest,
            verdict=Verdict.REQUIRE_APPROVAL,
            result_digest=None,
            approval_id=approval_id,
            latency_ms=0,
            tokens=0,
            dedup_hit=False,
            error_kind=ErrorKind.NEEDS_HUMAN,
        )
        self._metrics.record_call(
            task_id=ctx.task_id,
            tool=spec.name,
            verdict=Verdict.REQUIRE_APPROVAL,
            is_write=spec.is_write,
            error_kind=ErrorKind.NEEDS_HUMAN,
            dedup_hit=False,
        )
        return CallResult(
            tool_call_id=call_id,
            ok=False,
            verdict=Verdict.REQUIRE_APPROVAL,
            approval_id=approval_id,
            error_kind=ErrorKind.NEEDS_HUMAN,
            blocked=True,
            reason="approval_expired",
        )

    def _fail(
        self,
        call_id: str,
        spec: ToolSpec,
        ctx: InvokeContext,
        args_digest: str,
        error_kind: ErrorKind,
        reason: str,
        approval_id: str | None,
    ) -> CallResult:
        self._store.update_tool_call(
            call_id, status=CallStatus.FAILED, error_kind=error_kind, ended_at=self._clock.now()
        )
        self._audit.append(
            AuditKind.TOOL_FAILED,
            task_id=ctx.task_id,
            tool=spec.name,
            tool_call_id=call_id,
            error_kind=error_kind.value,
            retryable=False,
            attempt=0,
        )
        self._emit_trajectory(
            spec=spec,
            ctx=ctx,
            args_digest=args_digest,
            verdict=Verdict.ALLOW,
            result_digest=None,
            approval_id=approval_id,
            latency_ms=0,
            tokens=0,
            dedup_hit=False,
            error_kind=error_kind,
        )
        self._metrics.record_call(
            task_id=ctx.task_id,
            tool=spec.name,
            verdict=Verdict.ALLOW,
            is_write=spec.is_write,
            error_kind=error_kind,
            dedup_hit=False,
        )
        return CallResult(
            tool_call_id=call_id,
            ok=False,
            verdict=Verdict.ALLOW,
            error_kind=error_kind,
            approval_id=approval_id,
            reason=reason,
        )

    def _execute_with_timeout(
        self,
        adapter: ToolAdapter,
        args: Mapping[str, Any],
        ctx: InvokeContext,
        timeout_ms: int,
    ) -> Any:
        adapter_ctx = AdapterContext(
            task_id=ctx.task_id, step=ctx.step, call_id="", subject=ctx.subject
        )
        pool = ThreadPoolExecutor(max_workers=1)
        try:
            future = pool.submit(adapter.execute, args, adapter_ctx)
            try:
                return future.result(timeout=timeout_ms / 1000.0)
            except FuturesTimeout as exc:
                future.cancel()
                raise ToolTimeoutError(f"tool exceeded {timeout_ms} ms") from exc
        finally:
            pool.shutdown(wait=False)

    @staticmethod
    def _readback(adapter: ToolAdapter, args: Mapping[str, Any]) -> Any:
        try:
            return adapter.readback(args)
        except Exception:  # noqa: BLE001 - 读回失败视为未核实
            return None

    @staticmethod
    def _tokens(adapter: ToolAdapter, output: Any) -> int:
        fn = getattr(adapter, "tokens", None)
        if callable(fn):
            try:
                return int(fn(output))
            except Exception:  # noqa: BLE001
                return 0
        return 0

    @staticmethod
    def _truncate(output: Any, budget: int) -> Any:
        text = output if isinstance(output, str) else json.dumps(output, ensure_ascii=False, default=str)
        if len(text) <= budget:
            return output
        return {
            "truncated": True,
            "preview": text[:budget],
            "full_digest": content_digest(output),
            "full_chars": len(text),
        }

    @staticmethod
    def _note(exc: Exception) -> None:
        _ = exc  # 占位：M2 起接 trace

    def _emit_trajectory(
        self,
        *,
        spec: ToolSpec | None,
        ctx: InvokeContext,
        args_digest: str,
        verdict: Verdict,
        result_digest: str | None,
        approval_id: str | None,
        latency_ms: int,
        tokens: int,
        dedup_hit: bool,
        error_kind: ErrorKind | None,
        tool_name: str | None = None,
        attempt: int = 1,
    ) -> None:
        record = TrajectoryRecord(
            task_id=ctx.task_id,
            session_id=ctx.session_id,
            step=ctx.step,
            tool=tool_name or (spec.name if spec else "unknown"),
            protocol=spec.protocol if spec else Protocol_.BUILTIN,
            args_digest=args_digest,
            result_digest=result_digest,
            verdict=verdict,
            approval_id=approval_id,
            latency_ms=latency_ms,
            tokens=tokens,
            dedup_hit=dedup_hit,
            error_kind=error_kind,
            model_id=ctx.model_id,
            prompt_fingerprint=ctx.prompt_fingerprint,
            policy_fingerprint=self._policy.fingerprint,
            traj_id=f"{ctx.task_id}:{ctx.step}:{tool_name or (spec.name if spec else 'unknown')}",
            clearance=ctx.subject.clearance,
            tenant_id=ctx.subject.tenant_id,
            trace_id=ctx.trace_id,
            side_effect=spec.side_effect.value if spec else None,
            attempt=attempt,
        )
        self._trajectory.append(record)


def build_gateway(
    *,
    policy: PolicyEngine,
    audit: Any,
    store: StateStore,
    journal: SqliteJournalStore,
    registry: ToolRegistry,
    metrics: Metrics,
    trajectory: TrajectoryWriter,
    clock: Clock,
    ids: IdGen,
    verifier: Verifier | None = None,
    compensator: Compensator | None = None,
    max_attempts: int = 2,
) -> ToolGateway:
    return ToolGateway(
        policy=policy,
        audit=audit,
        store=store,
        journal=journal,
        registry=registry,
        metrics=metrics,
        trajectory=trajectory,
        clock=clock,
        ids=ids,
        verifier=verifier,
        compensator=compensator,
        max_attempts=max_attempts,
    )
