#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P1-02 ③：token / 凭据纪律（可执行断言，不靠口头承诺）。

断言：
1. 网关/审计/状态库/轨迹目录里**不出现** access_token / id_token / client_secret；
2. Web 启动期身份提示只写 stdout（`scripts/web_server.py::print_startup_identity`），
   不写 run_root / 日志 / 报告；
3. `static` 模式仍打印开发 key 提示，`oidc` 模式只打印登录 URL（不含令牌）。
"""

from __future__ import annotations

import importlib.util
import io
import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

from api_helpers import make_client
from authz.oidc import OIDCConfig

from mock_idp import MockIdP

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
CLIENT_ID = "gov-web"
REDIRECT_URI = "http://127.0.0.1:9999/callback"


@pytest.fixture(scope="module")
def idp():
    server = MockIdP(client_id=CLIENT_ID).start()
    try:
        yield server
    finally:
        server.stop()


def config_for(idp: MockIdP) -> OIDCConfig:
    return OIDCConfig(
        issuer=idp.issuer,
        client_id=CLIENT_ID,
        client_secret=idp.client_secret,
        redirect_uri=REDIRECT_URI,
        timeout_s=2.0,
    )


def stop_redirect(url: str) -> str:
    class _Stop(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):  # noqa: ANN002, ANN003
            return None

    opener = urllib.request.build_opener(_Stop)
    try:
        opener.open(url, timeout=5)
    except urllib.error.HTTPError as exc:
        return str(exc.headers.get("Location") or "")
    raise AssertionError("authorize endpoint did not redirect")


def login(client, idp: MockIdP, username: str):
    provider = client.app.state.gov.auth_provider
    request = provider.authorization_url(extra={"login_hint": username})
    location = stop_redirect(request.url)
    code = urllib.parse.parse_qs(urllib.parse.urlsplit(location).query)["code"][0]
    return provider.exchange_code(
        code, nonce=request.nonce, state=request.state, expected_state=request.state
    )


def walk_bytes(root: Path):
    for path in root.rglob("*"):
        if path.is_file():
            yield path, path.read_bytes()


def test_tokens_and_secret_never_hit_disk(rt, idp) -> None:
    client = make_client(rt, auth_mode="oidc", oidc_config=config_for(idp))
    tokens = login(client, idp, "reviewer")
    headers = {"Authorization": f"Bearer {tokens.access_token}"}
    assert client.get("/v1/models", headers=headers).status_code == 200
    assert client.get("/v1/usage", headers=headers).status_code == 200
    created = client.post(
        "/v1/tasks",
        json={"scenario": "policy_qa"},
        headers={**headers, "Idempotency-Key": "idem-token-discipline"},
    )
    assert created.status_code == 201, created.text
    rt.world.add_doc("doc-discipline", "token discipline")
    invoked = client.post(
        f"/v1/tasks/{created.json()['id']}/tool-calls",
        json={"tool": "lab.read_doc", "args": {"doc_id": "doc-discipline"}},
        headers=headers,
    )
    assert invoked.status_code == 200, invoked.text

    secret = (tokens.access_token + (tokens.id_token or "") + idp.client_secret).encode()
    assert len(secret) > 0
    leaked: list[str] = []
    for path, raw in walk_bytes(rt.root):
        if tokens.access_token.encode() in raw:
            leaked.append(f"{path.name}:access_token")
        if tokens.id_token and tokens.id_token.encode() in raw:
            leaked.append(f"{path.name}:id_token")
        if idp.client_secret.encode() in raw:
            leaked.append(f"{path.name}:client_secret")
    assert leaked == [], f"凭据出现在落盘文件里: {leaked}"

    # 审计里只有 subject（user_id/tenant/roles/clearance），没有令牌
    audit_text = (rt.root / "audit.jsonl").read_text(encoding="utf-8")
    assert "oa-2001" in audit_text
    assert tokens.access_token[:24] not in audit_text


def test_mock_idp_private_key_is_memory_only(rt, idp) -> None:
    """mock IdP 的 RSA 私钥只在测试进程内存里生成：不落盘、不进日志/报告。"""
    private_exponent = str(idp._key["d"]).encode()
    modulus = str(idp._key["n"]).encode()
    for path, raw in walk_bytes(rt.root):
        assert private_exponent not in raw, f"私钥 d 落盘: {path}"
        assert modulus not in raw, f"私钥模数 n 落盘: {path}"

    import mock_idp as mock_idp_module

    source = Path(mock_idp_module.__file__).read_text(encoding="utf-8")
    for forbidden in ("write_text", "mkstemp", "NamedTemporaryFile", "open("):
        assert forbidden not in source, f"mock IdP 不应写文件，发现 {forbidden!r}"


def _load_web_server():
    spec = importlib.util.spec_from_file_location(
        "web_server_p1_token_discipline", SCRIPTS / "web_server.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_web_startup_identity_prints_to_stdout_only(rt, idp, tmp_path) -> None:
    module = _load_web_server()
    app = module.create_app(
        rt,
        api_keys={},
        openapi_out=None,
        auth_mode="oidc",
        oidc_config=config_for(idp),
    )
    stream = io.StringIO()
    url = module.print_startup_identity(app, "127.0.0.1", 3082, stream=stream)
    assert url is not None and url.startswith(idp.issuer + "/authorize?")
    assert "state=" in url and "nonce=" in url
    assert idp.client_secret not in url
    output = stream.getvalue()
    assert "SSO 登录" in output and "不落日志/报告" in output
    state = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["state"][0]
    for path, raw in walk_bytes(tmp_path):
        assert state.encode() not in raw, f"登录 state 被写进 {path}"


def test_static_mode_still_prints_dev_key_hint(rt) -> None:
    module = _load_web_server()
    app = module.create_app(rt, api_keys={}, openapi_out=None, auth_mode="static")
    stream = io.StringIO()
    assert module.print_startup_identity(app, "127.0.0.1", 3082, stream=stream) is None
    assert "clerk-key" in stream.getvalue()
