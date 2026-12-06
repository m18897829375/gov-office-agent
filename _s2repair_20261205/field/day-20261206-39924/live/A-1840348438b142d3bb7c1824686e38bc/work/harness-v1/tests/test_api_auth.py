"""鉴权 / 健康检查 / 模型清单 / 统一错误体（M6-a）。"""

from __future__ import annotations

from api_helpers import bearer, error_code, make_client

from api.errors import CODE_STATUS


def test_healthz_needs_no_auth(rt) -> None:
    client = make_client(rt)
    resp = client.get("/v1/healthz")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["policy_fingerprint"].startswith("sha256:")
    assert body["model"] == "moe-a3b"
    assert body["tools"] >= 5
    # 每个响应都有 request id（头 + 错误体同源）
    assert resp.headers["X-Request-Id"].startswith("req-")


def test_missing_bearer_is_401(rt) -> None:
    client = make_client(rt)
    resp = client.get("/v1/models")
    assert resp.status_code == 401
    assert error_code(resp) == "unauthenticated"
    assert resp.json()["error"]["request_id"] == resp.headers["X-Request-Id"]


def test_unknown_key_is_401(rt) -> None:
    client = make_client(rt)
    resp = client.get("/v1/models", headers=bearer("nope"))
    assert resp.status_code == 401
    assert error_code(resp) == "unauthenticated"


def test_models_lists_single_model(rt) -> None:
    client = make_client(rt)
    resp = client.get("/v1/models", headers=bearer("clerk-key"))
    assert resp.status_code == 200
    models = resp.json()["models"]
    assert [m["id"] for m in models] == ["moe-a3b"]
    assert models[0]["context_window"] == 65536


def test_dev_subject_header_off_by_default(rt) -> None:
    client = make_client(rt)
    resp = client.get(
        "/v1/models",
        headers={"X-Subject-JSON": '{"user_id":"u","roles":["admin"],"clearance":"secret"}'},
    )
    assert resp.status_code == 401  # 默认关闭，dev 头不生效


def test_dev_subject_header_when_enabled(rt) -> None:
    client = make_client(rt, dev_subject=True)
    resp = client.get(
        "/v1/models",
        headers={"X-Subject-JSON": '{"user_id":"u","tenant_id":"t","roles":["admin"],"clearance":"secret"}'},
    )
    assert resp.status_code == 200


def test_error_codes_are_whitelisted() -> None:
    # 08 §3 的错误码表与实现同源
    assert set(CODE_STATUS) == {
        "invalid_request",
        "unauthenticated",
        "policy_denied",
        "clearance_exceeded",
        "not_found",
        "idempotency_conflict",
        "state_conflict",
        "schema_invalid",
        "budget_exhausted",
        "upstream_unavailable",
        "model_unavailable",
        "tool_timeout",
        "internal",
    }
    assert CODE_STATUS["budget_exhausted"] == 429
    assert CODE_STATUS["state_conflict"] == 409
