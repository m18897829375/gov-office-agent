"""轨迹流 / 审计导出 / resume / OpenAPI 固化 / 请求体错误（M6-a）。"""

from __future__ import annotations

import json

from api_helpers import bearer, call_tool, error_code, make_client, task_id

from api.app import create_app


def test_trajectory_stream_is_ndjson(rt) -> None:
    client = make_client(rt)
    tid = task_id(client, "clerk-key", idem="idem-traj")
    assert call_tool(client, tid, "lab.read_doc", {"doc_id": "d1"}, key="clerk-key").status_code == 200

    resp = client.get(f"/v1/tasks/{tid}/trajectory", headers=bearer("clerk-key"))
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/x-ndjson")
    lines = [line for line in resp.text.splitlines() if line.strip()]
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["task_id"] == tid
    assert record["tool"] == "lab.read_doc"
    assert record["verdict"] == "allow"


def test_trajectory_unknown_task_is_404(rt) -> None:
    client = make_client(rt)
    resp = client.get("/v1/tasks/task-9999/trajectory", headers=bearer("clerk-key"))
    assert resp.status_code == 404
    assert error_code(resp) == "not_found"


def test_audit_export_has_attachment_and_events(rt) -> None:
    client = make_client(rt)
    tid = task_id(client, "clerk-key", idem="idem-audit")
    call_tool(client, tid, "lab.read_doc", {"doc_id": "d1"}, key="clerk-key")

    resp = client.get(f"/v1/audit/export?task_id={tid}", headers=bearer("clerk-key"))
    assert resp.status_code == 200
    assert "attachment" in resp.headers["content-disposition"]
    lines = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
    assert lines, "audit export must not be empty"
    assert {e["task_id"] for e in lines} == {tid}
    assert any(e["kind"] == "decision.made" for e in lines)


def test_audit_export_requires_auth(rt) -> None:
    client = make_client(rt)
    resp = client.get("/v1/audit/export")
    assert resp.status_code == 401
    assert error_code(resp) == "unauthenticated"


def test_audit_export_clearance_guard(rt) -> None:
    client = make_client(rt)
    tid = task_id(client, "admin-key", idem="idem-audit-mask")
    resp = client.get(f"/v1/audit/export?task_id={tid}", headers=bearer("clerk-key"))
    assert resp.status_code == 403
    assert error_code(resp) == "clearance_exceeded"


def test_resume_without_pending_returns_zero(rt) -> None:
    client = make_client(rt)
    tid = task_id(client, "clerk-key", idem="idem-resume")
    call_tool(client, tid, "lab.read_doc", {"doc_id": "d1"}, key="clerk-key")
    resp = client.post(f"/v1/tasks/{tid}/resume", headers=bearer("clerk-key"))
    assert resp.status_code == 200
    assert resp.json()["count"] == 0


def test_non_object_body_is_400(rt) -> None:
    client = make_client(rt)
    resp = client.post(
        "/v1/tasks",
        content=b"[1,2,3]",
        headers={**bearer("clerk-key"), "Idempotency-Key": "idem-list", "Content-Type": "application/json"},
    )
    assert resp.status_code == 400
    assert error_code(resp) == "invalid_request"


def test_openapi_is_written_and_covers_endpoints(rt, tmp_path) -> None:
    out = tmp_path / "openapi.json"
    app = create_app(rt, api_keys={"k": {"user_id": "u", "roles": ["admin"], "clearance": "secret"}}, openapi_out=out)
    assert out.is_file()
    spec = json.loads(out.read_text(encoding="utf-8"))
    paths = spec["paths"]
    for path in (
        "/v1/healthz",
        "/v1/models",
        "/v1/tasks",
        "/v1/tasks/{task_id}",
        "/v1/tasks/{task_id}/tool-calls",
        "/v1/tasks/{task_id}/resume",
        "/v1/tasks/{task_id}/trajectory",
        "/v1/audit/export",
        "/v1/approvals/{approval_id}/decide",
    ):
        assert path in paths, f"missing path in openapi: {path}"
    op_ids = {
        op.get("operationId")
        for item in paths.values()
        for op in item.values()
        if isinstance(op, dict) and "operationId" in op
    }
    assert len(op_ids) >= 9
    assert app is not None
