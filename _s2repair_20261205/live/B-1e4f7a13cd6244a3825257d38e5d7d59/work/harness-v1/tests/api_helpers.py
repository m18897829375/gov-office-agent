"""API 测试共用夹具：路径引导、静态 key、TestClient 工厂。

约定：**只用 `TestClient`（ASGI 内），不启真实端口、不起常驻进程**。
"""

from __future__ import annotations

import sys
from pathlib import Path

HARNESS_ROOT = Path(__file__).resolve().parents[1]
for _p in (HARNESS_ROOT, HARNESS_ROOT / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from fastapi.testclient import TestClient  # noqa: E402

from api.app import create_app  # noqa: E402

# 静态 key → 声明（08 §4 的 claim 形状）
KEYS: dict[str, dict] = {
    "clerk-key": {
        "user_id": "clerk-01",
        "tenant_id": "t1",
        "roles": ["clerk"],
        "clearance": "public",
    },
    "internal-clerk-key": {
        "user_id": "clerk-02",
        "tenant_id": "t1",
        "roles": ["clerk"],
        "clearance": "internal",
    },
    "reviewer-key": {
        "user_id": "reviewer-01",
        "tenant_id": "t1",
        "roles": ["reviewer"],
        "clearance": "internal",
    },
    "admin-key": {
        "user_id": "admin-01",
        "tenant_id": "t1",
        "roles": ["admin"],
        "clearance": "sensitive",
    },
    "secret-key": {
        "user_id": "admin-02",
        "tenant_id": "t1",
        "roles": ["admin"],
        "clearance": "secret",
    },
}


def bearer(key: str = "clerk-key") -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def make_client(rt, **kwargs) -> TestClient:
    """建 ASGI 测试客户端。`openapi_out=None` 避免每次测试改写 api/openapi.json。"""
    kwargs.setdefault("openapi_out", None)
    app = create_app(rt, api_keys=KEYS, **kwargs)
    return TestClient(app)


def create_task(client: TestClient, key: str = "clerk-key", *, idem: str = "idem-1", **body) -> dict:
    payload = {"scenario": "policy_qa", **body}
    resp = client.post("/v1/tasks", json=payload, headers={**bearer(key), "Idempotency-Key": idem})
    assert resp.status_code in (200, 201), resp.text
    return resp.json()


def task_id(client: TestClient, key: str = "clerk-key", **kwargs) -> str:
    return create_task(client, key, **kwargs)["id"]


def call_tool(client: TestClient, task: str, tool: str, args: dict, key: str = "clerk-key"):
    return client.post(
        f"/v1/tasks/{task}/tool-calls",
        json={"tool": tool, "args": args},
        headers=bearer(key),
    )


def error_code(resp) -> str:
    return resp.json()["error"]["code"]


__all__ = [
    "KEYS",
    "HARNESS_ROOT",
    "bearer",
    "call_tool",
    "create_task",
    "error_code",
    "make_client",
    "task_id",
]
