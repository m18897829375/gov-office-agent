"""M6-b 收口验收：公开预检 / pre_approved / 一调用一行 / 审批队列 / 取消 / SSE。

全部用 `TestClient`（ASGI 内），不启真实端口。
"""

from __future__ import annotations

import re

import pytest

from api_helpers import bearer, call_tool, error_code, make_client, task_id

from gov_harness.gateway import InvokeContext
from gov_harness.models import AuditKind, Autonomy, Clearance, Subject, Verdict
from gov_harness.trajectory import read_trajectory


def _pending_write(
    client, *, key: str = "reviewer-key", idem: str = "idem-close"
) -> tuple[str, str, str]:
    tid = task_id(client, key, idem=idem)
    resp = call_tool(
        client, tid, "lab.write_record", {"record_id": "r-close", "text": "hello"}, key=key
    )
    assert resp.status_code == 202, resp.text
    body = resp.json()
    return tid, body["approval_id"], body["tool_call_id"]


def _subject(rt) -> Subject:
    return Subject(
        user_id="clerk-01",
        tenant_id="t1",
        roles=frozenset({"clerk"}),
        clearance=Clearance.PUBLIC,
    )


def _ctx(rt, tid: str, subject: Subject | None = None) -> InvokeContext:
    return InvokeContext(
        task_id=tid,
        step=1,
        session_id="sess-close",
        subject=subject or _subject(rt),
        autonomy=Autonomy.APPROVE_WRITES,
        model_id="moe-a3b",
        prompt_fingerprint="p",
        trace_id="tr-close",
        approver=None,
    )


# ---------------------------------------------------------------------------
# 1. validate_call：公开、无副作用
# ---------------------------------------------------------------------------
def test_validate_call_is_pure(rt) -> None:
    client = make_client(rt)
    tid = task_id(client, "clerk-key", idem="idem-validate")
    before_rows = len(rt.store.list_tool_calls(task_id=tid))
    before_audit = len(rt.audit.query(task_id=tid))
    before_traj = len(read_trajectory(rt.trajectory.path, task_id=tid))
    ctx = _ctx(rt, tid)

    assert rt.gateway.validate_call("lab.read_doc", {"doc_id": "d1"}, ctx) is None

    bad = rt.gateway.validate_call("lab.read_doc", {}, ctx)
    assert bad is not None and bad.verdict is Verdict.DENY
    assert bad.reason.startswith("invalid_args")

    unknown = rt.gateway.validate_call("lab.not_a_tool", {}, ctx)
    assert unknown is not None and unknown.reason == "unregistered_tool"

    assert len(rt.store.list_tool_calls(task_id=tid)) == before_rows
    assert len(rt.audit.query(task_id=tid)) == before_audit
    assert len(read_trajectory(rt.trajectory.path, task_id=tid)) == before_traj


# ---------------------------------------------------------------------------
# 2. 一次调用一行 + 一条 trajectory + pre_approved 审计
# ---------------------------------------------------------------------------
def test_one_call_one_row_and_one_trajectory(rt) -> None:
    client = make_client(rt)
    tid, approval_id, call_id = _pending_write(client, idem="idem-close-row")

    created = rt.store.list_tool_calls(task_id=tid)
    assert len(created) == 1 and created[0]["id"] == call_id

    resp = client.post(
        f"/v1/approvals/{approval_id}/decide",
        json={"decision": "approve", "reason": "ok"},
        headers=bearer("reviewer-key"),
    )
    assert resp.status_code == 200, resp.text

    rows = rt.store.list_tool_calls(task_id=tid)
    assert len(rows) == 1, f"一次调用只能一行，实际 {len(rows)}: {rows}"
    assert rows[0]["id"] == call_id
    assert rows[0]["status"] == "committed"
    row = rt.store.get_tool_call(call_id)
    assert row is not None and row["approval_id"] == approval_id

    records = read_trajectory(rt.trajectory.path, task_id=tid)
    assert len(records) == 1, f"一次调用只能一条 trajectory，实际 {len(records)}"


def test_pre_approved_reason_and_single_approval_request(rt) -> None:
    client = make_client(rt)
    tid, approval_id, _ = _pending_write(client, idem="idem-close-pre")

    resp = client.post(
        f"/v1/approvals/{approval_id}/decide",
        json={"decision": "approve"},
        headers=bearer("reviewer-key"),
    )
    assert resp.status_code == 200, resp.text

    decisions = rt.audit.query(task_id=tid, kind=AuditKind.DECISION_MADE)
    reasons = [e["fields"].get("reason", "") for e in decisions]
    assert any(r.startswith("pre_approved") for r in reasons), reasons
    assert any(e["fields"].get("verdict") == "allow" for e in decisions), decisions

    requested = rt.audit.query(task_id=tid, kind=AuditKind.APPROVAL_REQUESTED)
    assert len(requested) == 1, "预审批的执行位不得再产生第二张审批单"
    assert rt.audit.verify_chain()[0] is True


# ---------------------------------------------------------------------------
# 3. 审批队列
# ---------------------------------------------------------------------------
def test_approvals_queue_pending_and_pagination(rt) -> None:
    client = make_client(rt)
    _, ap1, _ = _pending_write(client, idem="idem-q1")
    _, ap2, _ = _pending_write(client, idem="idem-q2")

    page1 = client.get("/v1/approvals?status=pending&limit=1&offset=0", headers=bearer("reviewer-key"))
    assert page1.status_code == 200, page1.text
    body1 = page1.json()
    assert body1["count"] == 1
    assert body1["items"][0]["approval_id"] == ap1
    assert body1["items"][0]["status"] == "pending"

    page2 = client.get("/v1/approvals?status=pending&limit=1&offset=1", headers=bearer("reviewer-key"))
    assert page2.status_code == 200
    assert page2.json()["items"][0]["approval_id"] == ap2

    only_pending = client.get("/v1/approvals?status=pending&limit=50", headers=bearer("reviewer-key"))
    assert {i["approval_id"] for i in only_pending.json()["items"]} == {ap1, ap2}


def test_approvals_queue_requires_approver_role(rt) -> None:
    client = make_client(rt)
    _pending_write(client, idem="idem-q-role")
    resp = client.get("/v1/approvals", headers=bearer("clerk-key"))
    assert resp.status_code == 403
    assert error_code(resp) == "policy_denied"


# ---------------------------------------------------------------------------
# 4. 取消
# ---------------------------------------------------------------------------
def test_cancel_pending_is_idempotent(rt) -> None:
    client = make_client(rt)
    tid, approval_id, call_id = _pending_write(client, idem="idem-cancel")

    first = client.post(f"/v1/tasks/{tid}/cancel", headers=bearer("reviewer-key"))
    assert first.status_code == 200, first.text
    assert first.json()["cancelled"] == 1
    assert rt.store.get_approval(approval_id)["status"] == "rejected"
    assert rt.store.get_tool_call(call_id)["status"] == "denied"

    second = client.post(f"/v1/tasks/{tid}/cancel", headers=bearer("reviewer-key"))
    assert second.status_code == 200
    assert second.json()["cancelled"] == 0

    decide_after = client.post(
        f"/v1/approvals/{approval_id}/decide",
        json={"decision": "approve"},
        headers=bearer("reviewer-key"),
    )
    assert decide_after.status_code == 409


def test_cancel_after_executed_call_is_409(rt) -> None:
    client = make_client(rt)
    tid = task_id(client, "clerk-key", idem="idem-cancel-exe")
    executed = call_tool(client, tid, "lab.read_doc", {"doc_id": "d1"}, key="clerk-key")
    assert executed.status_code == 200, executed.text

    resp = client.post(f"/v1/tasks/{tid}/cancel", headers=bearer("clerk-key"))
    assert resp.status_code == 409
    assert error_code(resp) == "state_conflict"


# ---------------------------------------------------------------------------
# 5. SSE
# ---------------------------------------------------------------------------
def _events_text(client, tid: str, key: str = "clerk-key", last_id: str | None = None) -> str:
    headers = bearer(key)
    if last_id is not None:
        headers = {**headers, "Last-Event-ID": last_id}
    resp = client.get(f"/v1/tasks/{tid}/events", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/event-stream")
    return resp.text


def test_sse_stream_frames_and_last_event_id(rt) -> None:
    client = make_client(rt)
    tid = task_id(client, "clerk-key", idem="idem-sse")
    assert call_tool(client, tid, "lab.read_doc", {"doc_id": "d1"}, key="clerk-key").status_code == 200

    text = _events_text(client, tid)
    assert "event: tool.call" in text
    assert "event: tool.result" in text
    assert "event: end" in text

    ids = [int(m) for m in re.findall(r"^id: (\d+)$", text, re.M)]
    assert ids, "SSE 每帧必须带 id"
    assert ids == sorted(ids)

    resumed = _events_text(client, tid, last_id=str(ids[0]))
    assert f"id: {ids[0]}\n" not in resumed
    assert "event: end" in resumed
    if len(ids) > 1:
        assert f"id: {ids[1]}\n" in resumed


def test_sse_unknown_task_is_404(rt) -> None:
    client = make_client(rt)
    resp = client.get("/v1/tasks/task-9999/events", headers=bearer("clerk-key"))
    assert resp.status_code == 404
    assert error_code(resp) == "not_found"


# ---------------------------------------------------------------------------
# 6. OpenAPI 固化包含 M6-b 端点
# ---------------------------------------------------------------------------
def test_openapi_contains_m6b_paths(rt) -> None:
    client = make_client(rt)
    spec = client.get("/openapi.json").json()
    paths = set(spec["paths"])
    assert "/v1/approvals" in paths
    assert "/v1/tasks/{task_id}/cancel" in paths
    assert "/v1/tasks/{task_id}/events" in paths
    assert spec["info"]["version"] == "m6-b/v1"


# ---------------------------------------------------------------------------
# 7. 执行位边界：复用校验 / pre_approved 不能越权 / 参数校验
# ---------------------------------------------------------------------------
def test_call_id_reuse_mismatch_is_rejected(rt) -> None:
    client = make_client(rt)
    tid, _ap, call_id = _pending_write(client, idem="idem-reuse-mismatch")
    reviewer = Subject(
        user_id="reviewer-01",
        tenant_id="t1",
        roles=frozenset({"reviewer"}),
        clearance=Clearance.INTERNAL,
    )
    ctx = _ctx(rt, tid, reviewer)
    with pytest.raises(ValueError):
        rt.gateway.invoke(
            "lab.write_record",
            {"record_id": "different", "text": "x"},
            ctx,
            pre_approved=True,
            call_id=call_id,
        )


def test_pre_approved_cannot_override_deny(rt) -> None:
    client = make_client(rt)
    tid = task_id(client, "clerk-key", idem="idem-deny-pre")
    ctx = _ctx(rt, tid)  # clerk：对写工具是默认拒绝
    result = rt.gateway.invoke(
        "lab.write_record",
        {"record_id": "r-deny", "text": "x"},
        ctx,
        pre_approved=True,
    )
    assert result.ok is False
    assert result.verdict is Verdict.DENY
    assert rt.store.get_tool_call(result.tool_call_id)["status"] == "denied"


def test_pre_approved_allow_is_noop(rt) -> None:
    client = make_client(rt)
    tid = task_id(client, "clerk-key", idem="idem-allow-pre")
    ctx = _ctx(rt, tid)
    result = rt.gateway.invoke("lab.read_doc", {"doc_id": "d1"}, ctx, pre_approved=True)
    assert result.ok is True
    assert len(rt.store.list_tool_calls(task_id=tid)) == 1


def test_cancel_unknown_task_is_404(rt) -> None:
    client = make_client(rt)
    resp = client.post("/v1/tasks/task-9999/cancel", headers=bearer("clerk-key"))
    assert resp.status_code == 404
    assert error_code(resp) == "not_found"


def test_queue_invalid_status_is_400(rt) -> None:
    client = make_client(rt)
    resp = client.get("/v1/approvals?status=bogus", headers=bearer("reviewer-key"))
    assert resp.status_code == 400
    assert error_code(resp) == "invalid_request"


def test_queue_limit_validation_is_400(rt) -> None:
    client = make_client(rt)
    for query in ("limit=0", "limit=101", "offset=-1"):
        resp = client.get(f"/v1/approvals?{query}", headers=bearer("reviewer-key"))
        assert resp.status_code == 400, (query, resp.text)
        assert error_code(resp) == "invalid_request"


def test_sse_invalid_last_event_id_is_400(rt) -> None:
    client = make_client(rt)
    tid = task_id(client, "clerk-key", idem="idem-sse-bad")
    resp = client.get(
        f"/v1/tasks/{tid}/events",
        headers={**bearer("clerk-key"), "Last-Event-ID": "not-a-number"},
    )
    assert resp.status_code == 400
    assert error_code(resp) == "invalid_request"


def test_queue_empty_is_zero(rt) -> None:
    client = make_client(rt)
    body = client.get("/v1/approvals?status=pending", headers=bearer("reviewer-key")).json()
    assert body["count"] == 0 and body["items"] == []


def test_pre_approved_requires_approval_id(rt) -> None:
    """策略要求审批时，`pre_approved` 必须带审批单号——否则是一个无痕旁路。"""
    client = make_client(rt)
    tid = task_id(client, "reviewer-key", idem="idem-pre-noap")
    reviewer = Subject(
        user_id="reviewer-01",
        tenant_id="t1",
        roles=frozenset({"reviewer"}),
        clearance=Clearance.INTERNAL,
    )
    ctx = _ctx(rt, tid, reviewer)
    with pytest.raises(ValueError):
        rt.gateway.invoke(
            "lab.write_record",
            {"record_id": "r-noap", "text": "x"},
            ctx,
            pre_approved=True,
        )


def test_pre_approved_requires_approved_record(rt) -> None:
    """审批单必须存在、已批准、且 args_digest 匹配（否则 202 占位也能被"预批准"绕过）。"""
    client = make_client(rt)
    tid, approval_id, _ = _pending_write(client, idem="idem-pre-pending")
    reviewer = Subject(
        user_id="reviewer-01",
        tenant_id="t1",
        roles=frozenset({"reviewer"}),
        clearance=Clearance.INTERNAL,
    )
    ctx = _ctx(rt, tid, reviewer)
    args = {"record_id": "r-close", "text": "hello"}

    with pytest.raises(ValueError):
        rt.gateway.invoke("lab.write_record", args, ctx, pre_approved=True, approval_id="ap-9999")

    # 审批单仍 pending → 拒绝
    with pytest.raises(ValueError):
        rt.gateway.invoke("lab.write_record", args, ctx, pre_approved=True, approval_id=approval_id)

    # 批准后再用错参数 → args_digest 不匹配
    assert client.post(
        f"/v1/approvals/{approval_id}/decide",
        json={"decision": "approve"},
        headers=bearer("reviewer-key"),
    ).status_code == 200
    with pytest.raises(ValueError):
        rt.gateway.invoke(
            "lab.write_record",
            {"record_id": "other", "text": "hello"},
            ctx,
            pre_approved=True,
            approval_id=approval_id,
        )


def test_pending_call_records_decision_audit(rt) -> None:
    """202 时必须有 decision.made（否则"为何要求审批"在链上无记录）。"""
    client = make_client(rt)
    tid, approval_id, _ = _pending_write(client, idem="idem-pending-audit")
    decisions = rt.audit.query(task_id=tid, kind=AuditKind.DECISION_MADE)
    assert len(decisions) == 1
    fields = decisions[0]["fields"]
    assert fields["verdict"] == "require_approval"
    assert fields["matched_rule"] == "approve-write-record"
    assert rt.audit.verify_chain()[0] is True
    assert rt.store.get_approval(approval_id)["status"] == "pending"
