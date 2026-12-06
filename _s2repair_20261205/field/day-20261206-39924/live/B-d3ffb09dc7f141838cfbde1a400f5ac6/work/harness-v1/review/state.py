"""人审状态机（C2）：状态、迁移表、原因码与领域异常。

状态机与任务书 §5.1 一致：

    draft --submit--> pending_review --approve--> approved --finalize--> final
                           |  |
                           |  +--timeout(SLA)--> expired --resubmit--> pending_review
                           +--reject(reason)--> rejected --revise--> draft(revision+1)

v0 额外允许（文档已写明）：
- draft --revise--> draft(revision+1)          # 编辑
- draft/rejected --restore--> draft(revision+1) # 回退到更早 revision
- final --revise--> draft(revision+1)           # 新周期；旧 final 只读
- final --finalize--> final                     # 幂等

所有非法组合抛 `IllegalTransition`；由 service 在抛之前落 `review.invalid_transition` 审计。
"""

from __future__ import annotations

from enum import Enum

#: 驳回原因固定枚举（C1 PRD 与 API 共用；中文值即规范值）
REASON_CODES: tuple[str, ...] = (
    "要素缺失",
    "格式不合规",
    "事实错误",
    "引用不实",
    "口径不符",
    "其他",
)

DEFAULT_SLA_HOURS: float = 24.0


class ReviewState(str, Enum):
    DRAFT = "draft"
    PENDING_REVIEW = "pending_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    FINAL = "final"


class ReviewAction(str, Enum):
    SUBMIT = "submit"
    APPROVE = "approve"
    REJECT = "reject"
    REVISE = "revise"
    RESTORE = "restore"
    RESUBMIT = "resubmit"
    FINALIZE = "finalize"
    TIMEOUT = "timeout"


#: `(当前状态, 动作) -> 新状态`。未列出的组合一律非法。
TRANSITIONS: dict[tuple[ReviewState, ReviewAction], ReviewState] = {
    (ReviewState.DRAFT, ReviewAction.SUBMIT): ReviewState.PENDING_REVIEW,
    (ReviewState.DRAFT, ReviewAction.REVISE): ReviewState.DRAFT,
    (ReviewState.DRAFT, ReviewAction.RESTORE): ReviewState.DRAFT,
    (ReviewState.PENDING_REVIEW, ReviewAction.APPROVE): ReviewState.APPROVED,
    (ReviewState.PENDING_REVIEW, ReviewAction.REJECT): ReviewState.REJECTED,
    (ReviewState.PENDING_REVIEW, ReviewAction.TIMEOUT): ReviewState.EXPIRED,
    (ReviewState.REJECTED, ReviewAction.REVISE): ReviewState.DRAFT,
    (ReviewState.REJECTED, ReviewAction.RESTORE): ReviewState.DRAFT,
    (ReviewState.EXPIRED, ReviewAction.RESUBMIT): ReviewState.PENDING_REVIEW,
    (ReviewState.APPROVED, ReviewAction.FINALIZE): ReviewState.FINAL,
    (ReviewState.FINAL, ReviewAction.FINALIZE): ReviewState.FINAL,
    (ReviewState.FINAL, ReviewAction.REVISE): ReviewState.DRAFT,
}


class ReviewError(Exception):
    """人审领域异常基类。"""


class IllegalTransition(ReviewError):
    def __init__(
        self,
        state: ReviewState,
        action: ReviewAction,
        allowed: tuple[ReviewAction, ...] = (),
    ) -> None:
        self.state = state
        self.action = action
        self.allowed = tuple(allowed)
        allowed_text = ", ".join(a.value for a in self.allowed) or "(none)"
        super().__init__(
            f"illegal transition: state={state.value} action={action.value}; allowed={allowed_text}"
        )


class SelfReviewDenied(ReviewError):
    """提交人 = 审核人（按 user_id 判定）。"""


class ReasonCodeInvalid(ReviewError):
    """驳回原因码不在固定枚举内，或缺必填文本。"""


class ReviewNotFound(ReviewError):
    """任务/审批单不存在，或对当前主体不可见（不区分，防枚举）。"""


class ReviewForbidden(ReviewError):
    """角色/租户/创建人不允许该动作。"""


class StateConflict(ReviewError):
    """并发或状态已变（后到者 409）。"""


class GateBlocked(ReviewError):
    """业务门禁拦截（当前用于 S1 引用核验：批准前必须全部逐字命中）。"""


def allowed_actions(state: ReviewState) -> tuple[ReviewAction, ...]:
    return tuple(action for (current, action) in TRANSITIONS if current is state)


def next_state(state: ReviewState, action: ReviewAction) -> ReviewState:
    try:
        return TRANSITIONS[(state, action)]
    except KeyError as exc:
        raise IllegalTransition(state, action, allowed_actions(state)) from exc


def validate_reason(
    reason_code: str | None,
    reason_text: str | None,
    *,
    required: bool,
) -> tuple[str | None, str | None]:
    """校验并规范化原因码/文本。

    - `required=True`（驳回）时原因码必填，且必须是 `REASON_CODES` 之一；
    - 原因码为 `其他` 时文本必填；
    - `required=False`（批准）时原因码可空，但给了就必须合法。
    """
    code = (reason_code or "").strip() or None
    text = (reason_text or "").strip() or None
    if code is None:
        if required:
            raise ReasonCodeInvalid("reason_code is required for reject")
        return None, text
    if code not in REASON_CODES:
        raise ReasonCodeInvalid(
            f"unknown reason_code: {code!r}; allowed={list(REASON_CODES)}"
        )
    if code == "其他" and not text:
        raise ReasonCodeInvalid("reason_text is required when reason_code=其他")
    return code, text


__all__ = [
    "DEFAULT_SLA_HOURS",
    "REASON_CODES",
    "IllegalTransition",
    "GateBlocked",
    "ReasonCodeInvalid",
    "ReviewAction",
    "ReviewError",
    "ReviewForbidden",
    "ReviewNotFound",
    "ReviewState",
    "SelfReviewDenied",
    "StateConflict",
    "TRANSITIONS",
    "allowed_actions",
    "next_state",
    "validate_reason",
]
