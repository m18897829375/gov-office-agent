"""统一的机器可处理错误体（08 §3）。

约束：
- `error.code` 只取白名单值（不允许自由文本）；
- 每个错误都带 `request_id`（与响应头 `X-Request-Id` 同一值）；
- HTTP 状态由 `CODE_STATUS` 唯一决定，调用方不得随意覆盖（除非显式给出 status）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# 08 §3 的错误码表（唯一事实源）
CODE_STATUS: dict[str, int] = {
    "invalid_request": 400,
    "unauthenticated": 401,
    "policy_denied": 403,
    "clearance_exceeded": 403,
    "not_found": 404,
    "idempotency_conflict": 409,
    "state_conflict": 409,
    "schema_invalid": 422,
    "budget_exhausted": 429,
    "upstream_unavailable": 502,
    "model_unavailable": 503,
    "tool_timeout": 504,
    "internal": 500,
}


@dataclass
class ApiError(Exception):
    """业务错误。`status` 缺省由 code 决定。"""

    code: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)
    status: int | None = None

    def __post_init__(self) -> None:
        if self.code not in CODE_STATUS:
            raise ValueError(f"unknown api error code: {self.code!r}")
        if self.status is None:
            self.status = CODE_STATUS[self.code]
        super().__init__(f"{self.code}: {self.message}")

    def body(self, request_id: str) -> dict[str, Any]:
        err: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "request_id": request_id,
        }
        if self.details:
            err["details"] = self.details
        return {"error": err}


def error_payload(code: str, message: str, request_id: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    """给非异常路径（如 FastAPI 自带 422）用的同构错误体。"""
    err: dict[str, Any] = {"code": code, "message": message, "request_id": request_id}
    if details:
        err["details"] = details
    return {"error": err}
