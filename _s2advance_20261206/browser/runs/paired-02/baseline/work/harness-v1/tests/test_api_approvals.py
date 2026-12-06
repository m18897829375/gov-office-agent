"""两阶段审批：202 → decide(approve/reject) → 执行或终止（M6-a）。"""

from __future__ import annotations

from api_helpers import bearer, call_tool, error_code, make_client, task_id


def _pending_write(client, key: str = "reviewer-key", idem: str = "idem-ap") -> tuple[str, str]:
    tid = task_id(client, key, idem=idem)
    resp = call_tool(client, tid, "lab.write_record", {"record_id": "r-ap", "text": "hello"}, key=key)
    assert resp.status_code == 202, resp.text
    body = resp.json()
    return tid, body["approval_id"]


def test_write_returns_202_with_approval(rt) -> None:
    client = make_client(rt)
    tid, approval_id = _pending_write(client)
    task = client.get(f"/v1/tasks/{tid}", headers=bearer("reviewer-key")).json()
    assert task["status"] == "pending_approval"
    assert task["counts"]["pending_approvals"] == 1
    approval = rt.store.get_approval(approval_id)
    assert approval is not None and approval["status"] == "pending"


def test_approve_executes_and_is_audited(rt) -> None:
    client = make_client(rt)
    tid, approval_id = _pending_write(client, idem="idem-ap-ok")
    resp = client.post(
        f"/v1/approvals/{approval_id}/decide",
        json={"decision": "approve", "reason": "ok"},
        headers=bearer("reviewer-key"),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "approved" and body["executed"] is True
    assert body["result"]["ok"] is True

    approval = rt.store.get_approval(approval_id)
    assert approval["status"] == "approved"
    assert approval["approver"] == "reviewer-01"
    kinds = rt.audit.kinds(task_id=tid)
    assert "approval.requested" in kinds
    assert "approval.resolved" in kinds
    assert "tool.executed" in kinds
    assert rt.audit.verify_chain()[0] is True

    task = client.get(f"/v1/tasks/{tid}", headers=bearer("reviewer-key")).json()
    assert task["status"] == "running"
    assert task["counts"]["pending_approvals"] == 0


def test_double_decide_is_409(rt) -> None:
    client = make_client(rt)
    _, approval_id = _pending_write(client, idem="idem-ap-twice")
    first = client.post(
        f"/v1/approvals/{approval_id}/decide",
        json={"decision": "approve"},
        headers=bearer("reviewer-key"),
    )
    assert first.status_code == 200
    second = client.post(
        f"/v1/approvals/{approval_id}/decide",
        json={"decision": "approve"},
        headers=bearer("reviewer-key"),
    )
    assert second.status_code == 409
    assert error_code(second) == "state_conflict"


def test_reject_does_not_execute(rt) -> None:
    client = make_client(rt)
    tid, approval_id = _pending_write(client, idem="idem-ap-reject")
    resp = client.post(
        f"/v1/approvals/{approval_id}/decide",
        json={"decision": "reject", "reason": "not allowed"},
        headers=bearer("reviewer-key"),
    )
    assert resp.status_code == 200
    assert resp.json()["executed"] is False
    assert resp.json()["status"] == "rejected"
    assert rt.world.record_count() == 0
    task = client.get(f"/v1/tasks/{tid}", headers=bearer("reviewer-key")).json()
    assert task["status"] == "running"
    assert task["counts"]["pending_approvals"] == 0


def test_approver_role_is_enforced(rt) -> None:
    client = make_client(rt)
    _, approval_id = _pending_write(client, idem="idem-ap-role")
    resp = client.post(
        f"/v1/approvals/{approval_id}/decide",
        json={"decision": "approve"},
        headers=bearer("internal-clerk-key"),
    )
    assert resp.status_code == 403
    assert error_code(resp) == "policy_denied"
    assert resp.json()["error"]["details"]["required_role"] == "reviewer"


def test_admin_can_approve_reviewer_queue(rt) -> None:
    client = make_client(rt)
    _, approval_id = _pending_write(client, idem="idem-ap-admin")
    resp = client.post(
        f"/v1/approvals/{approval_id}/decide",
        json={"decision": "approve"},
        headers=bearer("admin-key"),
    )
    assert resp.status_code == 200
    assert resp.json()["executed"] is True


def test_unknown_approval_is_404(rt) -> None:
    client = make_client(rt)
    resp = client.post(
        "/v1/approvals/ap-9999/decide",
        json={"decision": "approve"},
        headers=bearer("reviewer-key"),
    )
    assert resp.status_code == 404
    assert error_code(resp) == "not_found"


def test_invalid_decision_is_400(rt) -> None:
    client = make_client(rt)
    _, approval_id = _pending_write(client, idem="idem-ap-bad")
    resp = client.post(
        f"/v1/approvals/{approval_id}/decide",
        json={"decision": "maybe"},
        headers=bearer("reviewer-key"),
    )
    assert resp.status_code == 400
    assert error_code(resp) == "invalid_request"


def test_verify_failure_after_approval_is_409_and_blocked(rt) -> None:
    client = make_client(rt)
    tid = task_id(client, "reviewer-key", idem="idem-ap-verify")
    pending = call_tool(
        client,
        tid,
        "lab.write_record",
        {"record_id": "r-fake", "text": "pretend", "_fake_success": True},
        key="reviewer-key",
    )
    assert pending.status_code == 202
    approval_id = pending.json()["approval_id"]
    resp = client.post(
        f"/v1/approvals/{approval_id}/decide",
        json={"decision": "approve"},
        headers=bearer("reviewer-key"),
    )
    assert resp.status_code == 409
    assert error_code(resp) == "state_conflict"
    assert rt.store.task_status(tid) == "blocked"
    kinds = rt.audit.kinds(task_id=tid)
    assert "verify.failed" in kinds
