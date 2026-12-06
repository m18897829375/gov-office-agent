"""人审 / 回退领域包（C2）。

对外入口：
- `ReviewService`：状态机 + 审批 + 回退 + SLA + 幂等/并发；
- `ReviewStore`：SQLAlchemy 2.0 表；
- `ReviewAudit`：独立人审审计链；
- `ReviewState` / `ReviewAction` / `REASON_CODES`：状态与原因码。

C2 只做领域层；HTTP 端点在 `api/scenarios.py`（C3），UI 在 `web/`（C4），
三场景生成与 e2e 在 `scenarios/`（C5）。
"""

from .audit import REVIEW_KINDS, ReviewAudit, ReviewAuditError
from .service import REVIEWER_ROLES, REVIEW_POLICY_VERSION, ReviewService
from .state import (
    DEFAULT_SLA_HOURS,
    REASON_CODES,
    GateBlocked,
    IllegalTransition,
    ReasonCodeInvalid,
    ReviewAction,
    ReviewError,
    ReviewForbidden,
    ReviewNotFound,
    ReviewState,
    SelfReviewDenied,
    StateConflict,
    allowed_actions,
    next_state,
    validate_reason,
)
from .store import Base, ReviewRow, ReviewStore, ReviewTaskRow, RevisionRow

__all__ = [
    "Base",
    "DEFAULT_SLA_HOURS",
    "GateBlocked",
    "IllegalTransition",
    "REASON_CODES",
    "REVIEWER_ROLES",
    "REVIEW_KINDS",
    "REVIEW_POLICY_VERSION",
    "ReasonCodeInvalid",
    "ReviewAction",
    "ReviewAudit",
    "ReviewAuditError",
    "ReviewError",
    "ReviewForbidden",
    "ReviewNotFound",
    "ReviewRow",
    "ReviewService",
    "ReviewState",
    "ReviewStore",
    "ReviewTaskRow",
    "RevisionRow",
    "SelfReviewDenied",
    "StateConflict",
    "allowed_actions",
    "next_state",
    "validate_reason",
]
