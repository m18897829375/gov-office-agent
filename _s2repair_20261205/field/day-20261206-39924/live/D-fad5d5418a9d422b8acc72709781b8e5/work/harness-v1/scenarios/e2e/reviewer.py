"""C5 e2e 审核人脚本：只做固定的人审动作（提交/批准/驳回），不参与生成。

审核人 reviewer-01 与起草人 clerk-01 是不同 user_id；服务端仍会做角色/自审/409 CAS 校验，
本脚本不是绕过，而是 e2e 的“人审动作”驱动。
"""

from __future__ import annotations

from typing import Any


class ReviewerError(RuntimeError):
    """e2e 审核动作失败（非预期的 HTTP 状态）。"""


class Reviewer:
    def __init__(
        self,
        client: Any,
        *,
        clerk_headers: dict[str, str],
        reviewer_headers: dict[str, str],
    ) -> None:
        self.client = client
        self.clerk_headers = clerk_headers
        self.reviewer_headers = reviewer_headers

    # ------------------------------------------------------------------
    def detail(self, task_id: str) -> dict[str, Any]:
        response = self.client.get(
            f"/v1/scenarios/tasks/{task_id}", headers=self.clerk_headers
        )
        if response.status_code != 200:
            raise ReviewerError(
                f"get task {task_id} -> {response.status_code}: {response.text[:300]}"
            )
        return response.json()

    def pending(self, task_id: str) -> dict[str, Any]:
        view = self.detail(task_id)
        pending = view.get("pending_review")
        if not pending:
            raise ReviewerError(f"task {task_id} has no pending review")
        return pending

    def submit(self, task_id: str) -> dict[str, Any]:
        response = self.client.post(
            f"/v1/scenarios/tasks/{task_id}/submit", headers=self.clerk_headers
        )
        if response.status_code != 200:
            raise ReviewerError(
                f"submit {task_id} -> {response.status_code}: {response.text[:300]}"
            )
        return response.json()

    def decide(
        self,
        review_id: str,
        decision: str,
        *,
        reason_code: str | None = None,
        reason_text: str | None = None,
        confirmed_decisions: list[int] | None = None,
    ) -> Any:
        body: dict[str, Any] = {"decision": decision}
        if confirmed_decisions is not None:
            body["confirmed_decisions"] = confirmed_decisions
        if reason_code is not None:
            body["reason_code"] = reason_code
        if reason_text is not None:
            body["reason_text"] = reason_text
        return self.client.post(
            f"/v1/scenarios/reviews/{review_id}/decide",
            json=body,
            headers=self.reviewer_headers,
        )

    def approve(self, task_id: str) -> Any:
        pending = self.pending(task_id)
        return self.decide(pending["id"], "approve")

    def reject(self, task_id: str, reason_code: str, reason_text: str = "") -> Any:
        pending = self.pending(task_id)
        return self.decide(
            pending["id"], "reject", reason_code=reason_code, reason_text=reason_text
        )


__all__ = ["Reviewer", "ReviewerError"]
