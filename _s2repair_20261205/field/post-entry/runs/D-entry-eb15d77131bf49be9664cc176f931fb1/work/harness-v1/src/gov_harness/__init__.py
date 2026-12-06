"""gov_harness —— 政务 Agent Harness 控制面（M1 最小闭环）。

M1 范围：策略判定、审计哈希链、状态与幂等、journal 重放、事实核对、指标、轨迹。
无网络、无端口、无常驻进程；全部模块可在无 DSH / 无 GPU 的机器上单测。
"""

from .audit import AuditChainError, AuditLog
from .fact import ReceiptVerifier, VerifyOutcome, Verifier
from .gateway import ApprovalOutcome, ApprovalRequest, InvokeContext, ToolGateway, build_gateway
from .journal import JournalEntry, JournalStore, ReplayPlan, SqliteJournalStore
from .metrics import Metrics, compute_from_trajectory
from .models import (
    ApprovalStatus,
    AuditKind,
    Autonomy,
    CallResult,
    CallStatus,
    Clearance,
    Decision,
    ErrorKind,
    FakeClock,
    IdGen,
    M1_TRAJECTORY_FIELDS,
    NetworkDecl,
    Protocol_,
    SeqIdGen,
    SideEffect,
    Subject,
    TaskStatus,
    ToolSpec,
    TrajectoryRecord,
    Verdict,
    content_digest,
)
from .policy import PolicyEngine, PolicyError, YamlPolicyEngine, apply_autonomy
from .registry import (
    AdapterContext,
    RegistrationError,
    ToolAdapter,
    ToolNeedsHuman,
    ToolRegistry,
    ToolTimeoutError,
    World,
    build_registry,
)
from .state import ClaimOutcome, IdempotencyConflict, StateStore
from .trajectory import TrajectoryError, TrajectoryWriter

__version__ = "0.1.0"

__all__ = [
    "ApprovalOutcome",
    "ApprovalRequest",
    "ApprovalStatus",
    "AuditChainError",
    "AuditKind",
    "AuditLog",
    "Autonomy",
    "CallResult",
    "CallStatus",
    "ClaimOutcome",
    "Clearance",
    "Decision",
    "ErrorKind",
    "FakeClock",
    "IdGen",
    "IdempotencyConflict",
    "InvokeContext",
    "JournalEntry",
    "JournalStore",
    "M1_TRAJECTORY_FIELDS",
    "Metrics",
    "NetworkDecl",
    "PolicyEngine",
    "PolicyError",
    "Protocol_",
    "ReceiptVerifier",
    "RegistrationError",
    "ReplayPlan",
    "SeqIdGen",
    "SideEffect",
    "SqliteJournalStore",
    "StateStore",
    "Subject",
    "TaskStatus",
    "ToolAdapter",
    "ToolGateway",
    "ToolNeedsHuman",
    "ToolRegistry",
    "ToolSpec",
    "ToolTimeoutError",
    "TrajectoryError",
    "TrajectoryRecord",
    "TrajectoryWriter",
    "Verdict",
    "VerifyOutcome",
    "Verifier",
    "World",
    "YamlPolicyEngine",
    "apply_autonomy",
    "build_gateway",
    "build_registry",
    "compute_from_trajectory",
    "content_digest",
]
