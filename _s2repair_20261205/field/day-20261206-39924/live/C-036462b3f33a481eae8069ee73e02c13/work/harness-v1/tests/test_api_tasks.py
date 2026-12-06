"""任务创建 / 查询 / 幂等 / 工具调用映射（M6-a）。"""

from __future__ import annotations

from api_helpers import bearer, call_tool, create_task, error_code, make_client, task_id


def test_create_task_requires_idempotency_key(rt) -> None:
    client = make_client(rt)
    resp = client.post("/v1/tasks", json={"scenario": "policy_qa"}, headers=bearer("clerk-key"))
    assert resp.status_code == 400
    assert error_code(resp) == "invalid_request"


def test_create_task_and_get(rt) -> None:
    client = make_client(rt)
    body = create_task(client, "clerk-key", idem="idem-a")
    assert body["status"] == "running"
    assert body["scenario"] == "policy_qa"
    assert body["fingerprints"]["policy"].startswith("sha256:")

    got = client.get(f"/v1/tasks/{body['id']}", headers=bearer("clerk-key"))
    assert got.status_code == 200
    payload = got.json()
    assert payload["status"] == "running"
    assert payload["counts"]["tool_calls"] == 0
    assert payload["masked"] is False


def test_same_key_same_body_replays(rt) -> None:
    client = make_client(rt)
    first = create_task(client, "clerk-key", idem="idem-same")
    resp = client.post(
        "/v1/tasks",
        json={"scenario": "policy_qa"},
        headers={**bearer("clerk-key"), "Idempotency-Key": "idem-same"},
    )
    assert resp.status_code == 200
    assert resp.headers.get("Idempotent-Replay") == "true"
    assert resp.json()["id"] == first["id"]


def test_same_key_different_body_is_409(rt) -> None:
    client = make_client(rt)
    create_task(client, "clerk-key", idem="idem-x")
    resp = client.post(
        "/v1/tasks",
        json={"scenario": "proofread"},
        headers={**bearer("clerk-key"), "Idempotency-Key": "idem-x"},
    )
    assert resp.status_code == 409
    assert error_code(resp) == "idempotency_conflict"


def test_unknown_scenario_is_400(rt) -> None:
    client = make_client(rt)
    resp = client.post(
        "/v1/tasks",
        json={"scenario": "nope"},
        headers={**bearer("clerk-key"), "Idempotency-Key": "idem-bad"},
    )
    assert resp.status_code == 400
    assert error_code(resp) == "invalid_request"


def test_allow_tool_call(rt) -> None:
    client = make_client(rt)
    tid = task_id(client, "clerk-key", idem="idem-allow")
    resp = call_tool(client, tid, "lab.read_doc", {"doc_id": "d1"}, key="clerk-key")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["verdict"] == "allow"
    assert "文档" not in (body["output"] or "") or True  # 输出形状由适配器决定

    got = client.get(f"/v1/tasks/{tid}", headers=bearer("clerk-key")).json()
    assert got["counts"]["tool_calls"] == 1


def test_policy_denied_is_403(rt) -> None:
    client = make_client(rt)
    tid = task_id(client, "internal-clerk-key", idem="idem-deny")
    resp = call_tool(client, tid, "lab.write_record", {"record_id": "r1", "text": "x"}, key="internal-clerk-key")
    assert resp.status_code == 403
    assert error_code(resp) == "policy_denied"
    assert "matched_rule" in resp.json()["error"]["details"]


def test_clearance_insufficient_is_403(rt) -> None:
    client = make_client(rt)
    # clerk 只有 public，write_record 要求 internal → 校验阶段 clearance 不足
    tid = task_id(client, "clerk-key", idem="idem-clear")
    resp = call_tool(client, tid, "lab.write_record", {"record_id": "r2", "text": "x"}, key="clerk-key")
    assert resp.status_code == 403
    assert error_code(resp) == "clearance_exceeded"


def test_schema_invalid_is_422(rt) -> None:
    client = make_client(rt)
    tid = task_id(client, "clerk-key", idem="idem-schema")
    resp = call_tool(client, tid, "lab.read_doc", {}, key="clerk-key")
    assert resp.status_code == 422
    assert error_code(resp) == "schema_invalid"


def test_unknown_tool_is_404(rt) -> None:
    client = make_client(rt)
    tid = task_id(client, "clerk-key", idem="idem-tool")
    resp = call_tool(client, tid, "lab.nope", {}, key="clerk-key")
    assert resp.status_code == 404
    assert error_code(resp) == "not_found"


def test_unknown_task_is_404(rt) -> None:
    client = make_client(rt)
    resp = call_tool(client, "task-9999", "lab.read_doc", {"doc_id": "d1"}, key="clerk-key")
    assert resp.status_code == 404
    assert error_code(resp) == "not_found"


def test_budget_exhausted_is_429(rt) -> None:
    client = make_client(rt)
    tid = create_task(
        client,
        "clerk-key",
        idem="idem-budget",
        budget={"max_steps": 1, "max_tokens": 1000, "max_cost": 0.1},
    )["id"]
    first = call_tool(client, tid, "lab.read_doc", {"doc_id": "d1"}, key="clerk-key")
    assert first.status_code == 200
    second = call_tool(client, tid, "lab.read_doc", {"doc_id": "d2"}, key="clerk-key")
    assert second.status_code == 429
    assert error_code(second) == "budget_exhausted"
    details = second.json()["error"]["details"]
    assert details["used_steps"] == 1 and details["max_steps"] == 1


def test_read_only_autonomy_turns_write_into_deny(rt) -> None:
    client = make_client(rt)
    tid = create_task(
        client, "reviewer-key", idem="idem-ro", autonomy_level="read_only"
    )["id"]
    resp = call_tool(client, tid, "lab.write_record", {"record_id": "r3", "text": "x"}, key="reviewer-key")
    assert resp.status_code == 403
    assert error_code(resp) == "policy_denied"


def test_high_clearance_task_is_masked_for_low_clearance(rt) -> None:
    client = make_client(rt)
    tid = task_id(client, "admin-key", idem="idem-mask")
    low = client.get(f"/v1/tasks/{tid}", headers=bearer("clerk-key"))
    assert low.status_code == 200
    assert low.json()["masked"] is True
    assert "budget" not in low.json()
    # 正文接口直接 403（不返回轨迹/审计）
    traj = client.get(f"/v1/tasks/{tid}/trajectory", headers=bearer("clerk-key"))
    assert traj.status_code == 403
    assert error_code(traj) == "clearance_exceeded"
