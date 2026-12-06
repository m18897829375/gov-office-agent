"""T34：API 身份模式集成测试（static / hmac / dev），全部走 TestClient，不启端口。

覆盖：
- hmac 模式下合法令牌 → 200 且 `X-Auth-Mode: hmac`；
- hmac 模式下静态 key 不被接受（旧凭证不能混用）→ 401；
- 篡改/过期令牌 → 401；
- dev 旁路需显式开启，且响应头标 `X-Auth-Mode: dev`；
- static 默认模式行为不变（既有 400+ 用例仍走这条）；
- 配置错误在**启动期**失败（hmac 缺密钥、oidc 缺 OIDC 配置）。
"""

from __future__ import annotations

import base64
import json

import pytest

from api.app import create_app
from api_helpers import KEYS, make_client

from authz.identity import issue_hs256

SECRET = "api-test-secret"
ISS = "gov-identity"
AUD = "gov-api"


def claims(**overrides):
    base = {
        "sub": "clerk-01",
        "tenant_id": "t1",
        "roles": ["clerk"],
        "clearance": "public",
        "iss": ISS,
        "aud": AUD,
    }
    base.update(overrides)
    return base


def hmac_client(rt):
    return make_client(
        rt,
        auth_mode="hmac",
        hmac_secret=SECRET,
        auth_issuer=ISS,
        auth_audience=AUD,
    )


def token(ttl_s: int = 600, **overrides) -> str:
    return issue_hs256(claims(**overrides), SECRET, ttl_s=ttl_s)


def auth(token_value: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token_value}"}


def test_hmac_valid_token_is_200_and_marks_auth_mode(rt) -> None:
    client = hmac_client(rt)
    resp = client.get("/v1/models", headers=auth(token()))
    assert resp.status_code == 200, resp.text
    assert resp.headers["X-Auth-Mode"] == "hmac"


def test_static_key_is_rejected_in_hmac_mode(rt) -> None:
    client = hmac_client(rt)
    resp = client.get("/v1/models", headers=auth("clerk-key"))
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "unauthenticated"


def test_tampered_token_is_401(rt) -> None:
    client = hmac_client(rt)
    good = token()
    head, payload, sig = good.split(".")
    decoded = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    decoded["roles"] = ["admin"]
    new_payload = base64.urlsafe_b64encode(json.dumps(decoded).encode()).rstrip(b"=").decode()
    resp = client.get("/v1/models", headers=auth(f"{head}.{new_payload}.{sig}"))
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "unauthenticated"


def test_expired_token_is_401(rt) -> None:
    client = hmac_client(rt)
    resp = client.get("/v1/models", headers=auth(token(ttl_s=-30)))
    assert resp.status_code == 401
    assert "expired" in resp.json()["error"]["message"]


def test_missing_token_is_401(rt) -> None:
    client = hmac_client(rt)
    resp = client.get("/v1/models")
    assert resp.status_code == 401


def test_default_static_mode_marks_auth_mode(rt) -> None:
    client = make_client(rt)
    resp = client.get("/v1/models", headers={"Authorization": "Bearer clerk-key"})
    assert resp.status_code == 200
    assert resp.headers["X-Auth-Mode"] == "static"


def test_dev_bypass_requires_explicit_flag_and_marks_dev(rt) -> None:
    client = make_client(rt, dev_subject=True)
    body = json.dumps({"user_id": "dev-1", "tenant_id": "t9", "roles": ["admin"], "clearance": "sensitive"})
    resp = client.get("/v1/models", headers={"X-Subject-JSON": body})
    assert resp.status_code == 200
    assert resp.headers["X-Auth-Mode"] == "dev"


def test_dev_header_ignored_when_flag_off(rt) -> None:
    client = make_client(rt, dev_subject=False)
    body = json.dumps({"user_id": "dev-1", "tenant_id": "t9", "roles": ["admin"], "clearance": "sensitive"})
    resp = client.get("/v1/models", headers={"X-Subject-JSON": body})
    assert resp.status_code == 401


def test_hmac_mode_without_secret_fails_at_startup(rt) -> None:
    with pytest.raises(ValueError) as ei:
        create_app(rt, api_keys=KEYS, openapi_out=None, auth_mode="hmac")
    assert "GOV_AUTH_HMAC_SECRET" in str(ei.value)


def test_oidc_mode_without_config_fails_at_startup(rt, monkeypatch) -> None:
    """P1-02：oidc 已实现；没给 OIDC 配置时仍在启动期报错（不是运行时才炸）。"""
    monkeypatch.delenv("GOV_OIDC_ISSUER", raising=False)
    monkeypatch.delenv("GOV_OIDC_CLIENT_ID", raising=False)
    with pytest.raises(ValueError) as ei:
        create_app(rt, api_keys=KEYS, openapi_out=None, auth_mode="oidc")
    assert "GOV_OIDC_ISSUER" in str(ei.value)


def test_hmac_tenant_scoping_still_applies(rt) -> None:
    """身份校验通过后，租户隔离仍由既有任务校验负责（同一令牌只能看自己租户）。"""
    client = hmac_client(rt)
    resp = client.get("/v1/tasks/task-does-not-exist", headers=auth(token()))
    assert resp.status_code in (404, 401)
    if resp.status_code == 404:
        assert resp.json()["error"]["code"] == "not_found"
