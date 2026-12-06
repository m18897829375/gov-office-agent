"""核心数据契约（M1）：ToolSpec / Subject / Decision / CallResult / TrajectoryRecord / Audit。

契约来源：`harness-v1/04-架构与控制面设计.md` §3（已冻结）。
本模块零第三方依赖，可单独导入与单测。
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any, Mapping, Protocol, Sequence

# --------------------------------------------------------------------------
# 序列化与摘要
# --------------------------------------------------------------------------


def _json_default(obj: Any) -> Any:
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, (set, frozenset)):
        return sorted(obj)
    if hasattr(obj, "to_dict"):
        return obj.to_dict()
    raise TypeError(f"not JSON serializable: {type(obj)!r}")


def canonical_json(obj: Any) -> str:
    """稳定序列化：键排序、紧凑分隔符、UTF-8 原样。"""
    return json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=_json_default
    )


def content_digest(obj: Any) -> str:
    """内容摘要，统一前缀 `sha256:`，用于 args_digest / result_digest / payload_digest。"""
    return "sha256:" + hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def text_digest(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------
# 枚举
# --------------------------------------------------------------------------


class SideEffect(str, Enum):
    NONE = "none"
    WRITE = "write"
    EXTERNAL = "external"


class Verdict(str, Enum):
    ALLOW = "allow"
    DENY = "deny"
    REQUIRE_APPROVAL = "require_approval"


class Clearance(str, Enum):
    PUBLIC = "public"
    INTERNAL = "internal"
    SENSITIVE = "sensitive"
    SECRET = "secret"


CLEARANCE_RANK: Mapping[Clearance, int] = {
    Clearance.PUBLIC: 0,
    Clearance.INTERNAL: 1,
    Clearance.SENSITIVE: 2,
    Clearance.SECRET: 3,
}


class Protocol_(str, Enum):
    """工具协议面（M1 只用 builtin；M2 起接 MCP）。

    `native` 对应 DSH 原生工具（2026-11-23 依据 E137 实测加入 04 §3.1 契约）。
    """

    MCP = "mcp"
    SKILL = "skill"
    PLUGIN = "plugin"
    BUILTIN = "builtin"
    NATIVE = "native"


class ErrorKind(str, Enum):
    RETRYABLE = "retryable"
    NON_RETRYABLE = "non_retryable"
    NEEDS_HUMAN = "needs_human"
    UPSTREAM_UNAVAILABLE = "upstream_unavailable"
    TIMEOUT = "timeout"


RETRYABLE_KINDS = frozenset({ErrorKind.RETRYABLE, ErrorKind.UPSTREAM_UNAVAILABLE, ErrorKind.TIMEOUT})


class ApprovalStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"


class TaskStatus(str, Enum):
    RUNNING = "running"
    BLOCKED = "blocked"
    COMPLETED = "completed"


class CallStatus(str, Enum):
    PENDING = "pending"
    CLAIMED = "claimed"
    EXECUTED = "executed"
    COMMITTED = "committed"
    DENIED = "denied"
    FAILED = "failed"
    BLOCKED = "blocked"


class Autonomy(str, Enum):
    """N 子系统的自治分级。"""

    READ_ONLY = "read_only"
    APPROVE_WRITES = "approve_writes"
    AUTONOMOUS_WITH_AUDIT = "autonomous_with_audit"


class AuditKind(str, Enum):
    DECISION_MADE = "decision.made"
    APPROVAL_REQUESTED = "approval.requested"
    APPROVAL_RESOLVED = "approval.resolved"
    TOOL_EXECUTED = "tool.executed"
    TOOL_FAILED = "tool.failed"
    VERIFY_FAILED = "verify.failed"
    # T21：补偿结果（第 7 类，2026-11-24 依据 E151 于 04 §3.2 修订）
    COMPENSATION_APPLIED = "compensation.applied"


class JournalPhase(str, Enum):
    BEGIN = "begin"
    COMMIT = "commit"


# --------------------------------------------------------------------------
# 时钟与 ID（必须可注入，保证确定性）
# --------------------------------------------------------------------------


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now()


class FakeClock:
    """测试用时钟：显式推进，不随真实时间漂移。"""

    def __init__(self, start: datetime) -> None:
        self._now = start

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> None:
        from datetime import timedelta

        self._now = self._now + timedelta(seconds=seconds)


class IdGen(Protocol):
    def new(self, kind: str) -> str: ...


class SeqIdGen:
    """确定性 ID：`<prefix>-0001` 递增（**仅**用于单测注入）。

    注意：这是**进程内**计数器，重启后从 1 重来。生产装配（`build_runtime`）
    默认用 `state.StoreIdGen`（持久化原子分配），否则崩溃/重启后新建的
    `tool_calls.id` 会与已落库主键冲突（T15 修复的缺陷）。
    """

    def __init__(self) -> None:
        self._counters: dict[str, int] = {}

    def new(self, kind: str) -> str:
        n = self._counters.get(kind, 0) + 1
        self._counters[kind] = n
        return f"{kind}-{n:04d}"


# --------------------------------------------------------------------------
# ToolSpec（12 字段，04 §3.1）
# --------------------------------------------------------------------------


_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]*$")


@dataclass(frozen=True)
class NetworkDecl:
    """egress 声明。`declared=False` 表示未声明 → 网关直接 deny(egress)。"""

    declared: bool = False
    domains: tuple[str, ...] = ()

    @staticmethod
    def no_egress() -> "NetworkDecl":
        return NetworkDecl(declared=True, domains=())

    @staticmethod
    def allowlist(domains: Sequence[str]) -> "NetworkDecl":
        return NetworkDecl(declared=True, domains=tuple(domains))

    @property
    def needs_network(self) -> bool:
        return bool(self.domains)

    def to_dict(self) -> dict[str, Any]:
        return {"declared": self.declared, "domains": list(self.domains)}


@dataclass(frozen=True)
class ToolSpec:
    name: str
    version: str
    schema: Mapping[str, Any]
    side_effect: SideEffect
    idempotency_key: str | None
    network: NetworkDecl | None
    max_clearance: Clearance
    timeout_ms: int
    result_budget_chars: int
    protocol: Protocol_
    verify_spec: Mapping[str, Any] | None = None
    compensate: str = "none"

    def __post_init__(self) -> None:
        # 2026-11-24（T18）：`native` 协议对应 DSH 原生工具（pwsh/read/write…），
        # 这些名字**没有命名空间**，因此不再强制 `namespace.tool` 形式。
        protocol_value = self.protocol.value if isinstance(self.protocol, Protocol_) else None
        name_ok = bool(_NAME_RE.match(self.name))
        if protocol_value == "native":
            if not name_ok:
                raise ValueError(f"invalid native tool name: {self.name!r}")
        elif not name_ok or "." not in self.name:
            raise ValueError(f"invalid tool name (need namespace.tool): {self.name!r}")
        if not str(self.version).strip():
            raise ValueError("version must not be empty")
        if not isinstance(self.schema, Mapping):
            raise ValueError("schema must be a JSON Schema object")
        if not isinstance(self.side_effect, SideEffect):
            raise ValueError(f"side_effect must be SideEffect, got {self.side_effect!r}")
        if self.side_effect is not SideEffect.NONE and not self.idempotency_key:
            raise ValueError(
                f"tool {self.name}: side_effect={self.side_effect.value} requires idempotency_key template"
            )
        if self.timeout_ms <= 0:
            raise ValueError("timeout_ms must be > 0")
        if self.result_budget_chars <= 0:
            raise ValueError("result_budget_chars must be > 0")
        if not isinstance(self.protocol, Protocol_):
            raise ValueError(f"protocol must be Protocol_, got {self.protocol!r}")
        if self.compensate not in {"auto", "manual", "none"}:
            raise ValueError(f"compensate must be auto|manual|none, got {self.compensate!r}")

    @property
    def is_write(self) -> bool:
        return self.side_effect is not SideEffect.NONE

    def fingerprint(self) -> str:
        return content_digest(
            {
                "name": self.name,
                "version": self.version,
                "schema": self.schema,
                "side_effect": self.side_effect,
                "idempotency_key": self.idempotency_key,
                "network": self.network.to_dict() if self.network else None,
                "max_clearance": self.max_clearance,
                "timeout_ms": self.timeout_ms,
                "result_budget_chars": self.result_budget_chars,
                "protocol": self.protocol,
                "verify_spec": self.verify_spec,
                "compensate": self.compensate,
            }
        )


def render_idempotency_key(template: str, *, task_id: str, step: int, args: Mapping[str, Any]) -> str:
    """渲染幂等键模板，支持 `{task_id}`、`{step}`、`{args.<dotted.path>}`。

    未解析的占位符会抛错（fail-closed），避免不同调用共用一个键。
    """

    def _arg(path: str) -> Any:
        cur: Any = args
        for part in path.split("."):
            if not isinstance(cur, Mapping) or part not in cur:
                raise KeyError(f"idempotency_key placeholder {{args.{path}}} missing in args")
            cur = cur[part]
        return cur

    def _sub(match: re.Match[str]) -> str:
        token = match.group(1)
        if token == "task_id":
            return task_id
        if token == "step":
            return str(step)
        if token.startswith("args."):
            return str(_arg(token[len("args.") :]))
        raise KeyError(f"unknown idempotency_key placeholder: {{{token}}}")

    rendered = re.sub(r"\{([^{}]+)\}", _sub, template)
    if not rendered:
        raise ValueError("rendered idempotency key is empty")
    return rendered


# --------------------------------------------------------------------------
# 主体 / 决策 / 结果
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Subject:
    user_id: str
    tenant_id: str
    roles: frozenset[str]
    clearance: Clearance

    def has_role(self, role: str | None) -> bool:
        return role is None or role in self.roles

    def to_dict(self) -> dict[str, Any]:
        return {
            "user_id": self.user_id,
            "tenant_id": self.tenant_id,
            "roles": sorted(self.roles),
            "clearance": self.clearance.value,
        }


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    reason: str
    matched_rule: str
    policy_fingerprint: str
    required_role: str | None = None
    autonomy_applied: bool = False

    @property
    def allowed(self) -> bool:
        return self.verdict is Verdict.ALLOW


@dataclass(frozen=True)
class CallResult:
    tool_call_id: str
    ok: bool
    verdict: Verdict
    output: Any = None
    digest: str | None = None
    error_kind: ErrorKind | None = None
    latency_ms: int = 0
    dedup_hit: bool = False
    tokens: int = 0
    approval_id: str | None = None
    blocked: bool = False
    reason: str | None = None
    attempts: int = 0


# --------------------------------------------------------------------------
# 轨迹（04 §3.4 的 16 个 M1 必填字段 + 07 §1 的 O 阶段扩展）
# --------------------------------------------------------------------------

M1_TRAJECTORY_FIELDS: tuple[str, ...] = (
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
)

# 2026-11-24（T18，依据 E148）：为消除轨迹指标的"代理口径"新增的两个**可选**字段。
# - side_effect：none | write | external（工具的真实副作用类型，发射时从 ToolSpec 取）
# - attempt：本次调用是第几次尝试（>1 才能精确算 retry_rate）
# 旧记录没有这两个字段，仍合法；指标计算会回退到代理口径并在报告里标 proxy=true。
M1_TRAJECTORY_OPTIONAL_FIELDS: tuple[str, ...] = ("side_effect", "attempt")


@dataclass(frozen=True)
class TrajectoryRecord:
    # --- M1 必填 16 ---
    task_id: str
    session_id: str
    step: int
    tool: str
    protocol: Protocol_
    args_digest: str
    result_digest: str | None
    verdict: Verdict
    approval_id: str | None
    latency_ms: int
    tokens: int
    dedup_hit: bool
    error_kind: ErrorKind | None
    model_id: str
    prompt_fingerprint: str
    policy_fingerprint: str
    # --- O 阶段扩展（M1 落盘即带默认值，便于后续直接复用） ---
    traj_id: str | None = None
    kind: str = "tool_call"
    clearance: Clearance = Clearance.INTERNAL
    tenant_id: str = ""
    trace_id: str | None = None
    label: Mapping[str, Any] | None = None
    review: Mapping[str, Any] | None = None
    # --- 2026-11-24 可选字段（T18）：旧记录缺省仍合法 ---
    side_effect: str | None = None
    attempt: int = 1

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "task_id": self.task_id,
            "session_id": self.session_id,
            "step": self.step,
            "tool": self.tool,
            "protocol": self.protocol.value,
            "args_digest": self.args_digest,
            "result_digest": self.result_digest,
            "verdict": self.verdict.value,
            "approval_id": self.approval_id,
            "latency_ms": self.latency_ms,
            "tokens": self.tokens,
            "dedup_hit": self.dedup_hit,
            "error_kind": self.error_kind.value if self.error_kind else None,
            "model_id": self.model_id,
            "prompt_fingerprint": self.prompt_fingerprint,
            "policy_fingerprint": self.policy_fingerprint,
            "traj_id": self.traj_id,
            "kind": self.kind,
            "clearance": self.clearance.value,
            "tenant_id": self.tenant_id,
            "trace_id": self.trace_id,
            "label": dict(self.label) if self.label else None,
            "review": dict(self.review) if self.review else None,
        }
        # 可选字段：side_effect 仅在已知时写出；attempt 总是写出（默认 1）。
        if self.side_effect is not None:
            data["side_effect"] = self.side_effect
        data["attempt"] = int(self.attempt)
        return data

    def missing_required(self) -> list[str]:
        data = self.to_dict()
        return [key for key in M1_TRAJECTORY_FIELDS if key not in data]


# --------------------------------------------------------------------------
# 审计事件
# --------------------------------------------------------------------------

AUDIT_REQUIRED_FIELDS: Mapping[AuditKind, tuple[str, ...]] = {
    AuditKind.DECISION_MADE: (
        "seq",
        "ts",
        "task_id",
        "tool",
        "verdict",
        "reason",
        "matched_rule",
        "policy_fingerprint",
    ),
    AuditKind.APPROVAL_REQUESTED: (
        "approval_id",
        "tool_call_id",
        "args_digest",
        "requester",
        "required_role",
    ),
    AuditKind.APPROVAL_RESOLVED: ("approval_id", "status", "approver", "decided_at", "reason"),
    AuditKind.TOOL_EXECUTED: (
        "tool_call_id",
        "tool",
        "latency_ms",
        "result_digest",
        "dedup_hit",
        "tokens",
    ),
    AuditKind.TOOL_FAILED: ("tool_call_id", "error_kind", "retryable", "attempt"),
    AuditKind.VERIFY_FAILED: (
        "tool_call_id",
        "expected_digest",
        "actual_digest",
        "escalate_to",
    ),
    # T21：status ∈ ok|failed|skipped；skipped 表示 manual/none 或"无 undo 工具但策略不要求补偿"
    AuditKind.COMPENSATION_APPLIED: (
        "tool_call_id",
        "tool",
        "status",
        "reason",
        "compensation_tool",
        "latency_ms",
    ),
}


@dataclass(frozen=True)
class AuditEvent:
    seq: int
    ts: str
    kind: AuditKind
    task_id: str | None
    tool: str | None
    fields: Mapping[str, Any]
    prev_hash: str
    hash: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "ts": self.ts,
            "kind": self.kind.value,
            "task_id": self.task_id,
            "tool": self.tool,
            "fields": dict(self.fields),
            "prev_hash": self.prev_hash,
            "hash": self.hash,
        }


def audit_payload(event: Mapping[str, Any]) -> str:
    """审计哈希的原文：除 hash 之外的全部字段，稳定序列化。"""
    body = {k: v for k, v in event.items() if k != "hash"}
    return canonical_json(body)


def audit_hash(prev_hash: str, event: Mapping[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(
        (prev_hash + "|" + audit_payload(event)).encode("utf-8")
    ).hexdigest()
