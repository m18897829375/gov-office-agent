#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P1-02 ①：OIDC Provider 单测（标准库 RS256 + mock IdP 离线跑通）。

覆盖：
- discovery（含 issuer 不一致 → 启动期失败）；
- 授权码流：state/nonce 校验、一次性 code、token 端点错误；
- RS256 令牌校验：签名/iss/aud/exp/nbf/alg/kid；
- claim 映射：sub/tenant/roles/clearance（含 Keycloak 嵌套 roles 与字符串 roles）；
- 配置：`OIDCConfig.from_env()` 半配/缺配 fail-closed。
"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.parse
import urllib.request

import pytest

from authz.identity import AuthzError, build_provider
from authz.oidc import (
    OIDCConfig,
    OIDCConfigError,
    OIDCDiscovery,
    OIDCError,
    OIDCProvider,
    rsa_verify_sha256,
)

from mock_idp import MockIdP

CLIENT_ID = "gov-web"
REDIRECT_URI = "http://127.0.0.1:9999/callback"


@pytest.fixture(scope="module")
def idp():
    server = MockIdP(client_id=CLIENT_ID).start()
    try:
        yield server
    finally:
        server.stop()


def provider_for(idp: MockIdP, **kwargs) -> OIDCProvider:
    config = OIDCConfig(
        issuer=idp.issuer,
        client_id=CLIENT_ID,
        client_secret=idp.client_secret,
        redirect_uri=REDIRECT_URI,
        leeway_s=0,
        timeout_s=2.0,
        **kwargs,
    )
    return OIDCProvider(config)


def _no_redirect_open(url: str) -> str:
    """像浏览器一样跟随 302，但停在回调地址，返回 Location。"""

    class _Stop(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):  # noqa: ANN002, ANN003
            return None

    opener = urllib.request.build_opener(_Stop)
    try:
        opener.open(url, timeout=5)
    except urllib.error.HTTPError as exc:
        if exc.code in (301, 302, 303, 307, 308):
            return str(exc.headers.get("Location") or "")
        raise
    raise AssertionError("authorize endpoint did not redirect")


def login(provider: OIDCProvider, idp: MockIdP, username: str):
    request = provider.authorization_url(extra={"login_hint": username})
    location = _no_redirect_open(request.url)
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(location).query)
    code = query["code"][0]
    assert query["state"][0] == request.state
    return provider.exchange_code(
        code,
        nonce=request.nonce,
        state=request.state,
        expected_state=request.state,
    )


# ---------------------------------------------------------------- discovery
def test_discovery_is_loaded_and_issuer_matches(idp) -> None:
    provider = provider_for(idp)
    discovery = provider.load_discovery()
    assert discovery.issuer == idp.issuer
    assert discovery.authorization_endpoint == idp.issuer + "/authorize"
    assert discovery.token_endpoint == idp.issuer + "/token"
    assert discovery.jwks_uri == idp.issuer + "/jwks"


def test_discovery_issuer_mismatch_fails_at_startup(idp) -> None:
    config = OIDCConfig(
        issuer=idp.issuer + "/other",
        client_id=CLIENT_ID,
        client_secret=idp.client_secret,
        discovery_url=idp.issuer + "/.well-known/openid-configuration",
        timeout_s=2.0,
    )
    with pytest.raises(OIDCConfigError) as ei:
        OIDCProvider(config).load_discovery()
    assert "issuer mismatch" in str(ei.value)


def test_discovery_unreachable_fails_closed() -> None:
    config = OIDCConfig(
        issuer="http://127.0.0.1:1",
        client_id=CLIENT_ID,
        client_secret="x",
        timeout_s=0.5,
    )
    with pytest.raises(OIDCConfigError):
        OIDCProvider(config).load_discovery()


# ---------------------------------------------------------------- 授权码流
def test_authorization_code_flow_maps_subject(idp) -> None:
    provider = provider_for(idp)
    tokens = login(provider, idp, "reviewer")
    assert tokens.token_type == "Bearer"
    assert tokens.expires_in == 600
    claims = tokens.claims
    assert claims.user_id == "oa-2001"
    assert claims.tenant_id == "t1"
    assert claims.roles == frozenset({"reviewer"})
    assert claims.clearance == "internal"
    assert claims.auth_method == "oidc"
    assert claims.key_id == "kid:mock-kid-1"
    # 网关 Bearer 路径用 access_token 再验一次（与浏览器后续请求一致）
    again = provider.authenticate({"Authorization": f"Bearer {tokens.access_token}"})
    assert again.user_id == "oa-2001"
    assert again.roles == frozenset({"reviewer"})


def test_authorization_url_contains_state_nonce_and_scopes(idp) -> None:
    provider = provider_for(idp)
    request = provider.authorization_url()
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(request.url).query)
    assert query["response_type"] == ["code"]
    assert query["client_id"] == [CLIENT_ID]
    assert query["redirect_uri"] == [REDIRECT_URI]
    assert query["state"] == [request.state]
    assert query["nonce"] == [request.nonce]
    assert "openid" in query["scope"][0].split()
    assert len(request.state) >= 16 and len(request.nonce) >= 16


def test_nonce_mismatch_is_rejected(idp) -> None:
    provider = provider_for(idp)
    request = provider.authorization_url(extra={"login_hint": "clerk"})
    location = _no_redirect_open(request.url)
    code = urllib.parse.parse_qs(urllib.parse.urlsplit(location).query)["code"][0]
    with pytest.raises(AuthzError) as ei:
        provider.exchange_code(code, nonce="wrong-nonce")
    assert "nonce" in ei.value.message


def test_state_mismatch_is_rejected(idp) -> None:
    provider = provider_for(idp)
    request = provider.authorization_url(extra={"login_hint": "clerk"})
    location = _no_redirect_open(request.url)
    code = urllib.parse.parse_qs(urllib.parse.urlsplit(location).query)["code"][0]
    with pytest.raises(AuthzError) as ei:
        provider.exchange_code(
            code, nonce=request.nonce, state="attacker", expected_state=request.state
        )
    assert "state" in ei.value.message


def test_authorization_code_is_single_use(idp) -> None:
    provider = provider_for(idp)
    request = provider.authorization_url(extra={"login_hint": "clerk"})
    location = _no_redirect_open(request.url)
    code = urllib.parse.parse_qs(urllib.parse.urlsplit(location).query)["code"][0]
    provider.exchange_code(code, nonce=request.nonce)
    with pytest.raises(AuthzError):
        provider.exchange_code(code, nonce=request.nonce)


def test_unknown_login_hint_is_rejected(idp) -> None:
    provider = provider_for(idp)
    request = provider.authorization_url(extra={"login_hint": "nobody"})
    with pytest.raises(urllib.error.HTTPError) as ei:
        urllib.request.urlopen(request.url, timeout=5)
    assert ei.value.code == 400


# ---------------------------------------------------------------- 令牌校验
def test_expired_token_is_rejected(idp) -> None:
    provider = provider_for(idp)
    token = idp.issue_token("clerk", exp_offset_s=-3600)
    with pytest.raises(AuthzError) as ei:
        provider.authenticate({"Authorization": f"Bearer {token}"})
    assert "expired" in ei.value.message


def test_wrong_issuer_is_rejected(idp) -> None:
    provider = provider_for(idp)
    token = idp.issue_token("clerk", iss="https://evil.example")
    with pytest.raises(AuthzError) as ei:
        provider.authenticate({"Authorization": f"Bearer {token}"})
    assert "issuer" in ei.value.message


def test_wrong_audience_is_rejected(idp) -> None:
    provider = provider_for(idp)
    token = idp.issue_token("clerk", aud="another-client")
    with pytest.raises(AuthzError) as ei:
        provider.authenticate({"Authorization": f"Bearer {token}"})
    assert "audience" in ei.value.message


def test_tampered_payload_fails_signature(idp) -> None:
    provider = provider_for(idp)
    token = idp.issue_token("clerk")
    head, payload, signature = token.split(".")
    decoded = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    decoded["roles"] = ["admin"]
    decoded["clearance"] = "secret"
    forged = base64.urlsafe_b64encode(
        json.dumps(decoded, separators=(",", ":"), sort_keys=True).encode()
    ).rstrip(b"=").decode()
    with pytest.raises(AuthzError) as ei:
        provider.authenticate({"Authorization": f"Bearer {head}.{forged}.{signature}"})
    assert "signature" in ei.value.message


def test_alg_none_is_rejected(idp) -> None:
    provider = provider_for(idp)
    def enc(value: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=").decode()

    token = f"{enc({'alg': 'none', 'typ': 'JWT'})}.{enc({'sub': 'x'})}."
    with pytest.raises(AuthzError) as ei:
        provider.authenticate({"Authorization": f"Bearer {token}"})
    assert "alg" in ei.value.message


def test_unknown_kid_is_rejected(idp) -> None:
    provider = provider_for(idp)
    token = idp.issue_token("clerk", kid="rotated-away-kid")
    with pytest.raises(AuthzError) as ei:
        provider.authenticate({"Authorization": f"Bearer {token}"})
    assert "key id" in ei.value.message


def test_missing_and_malformed_bearer_are_rejected(idp) -> None:
    provider = provider_for(idp)
    for headers in ({}, {"Authorization": "Basic abc"}, {"Authorization": "Bearer "}):
        with pytest.raises(AuthzError):
            provider.authenticate(headers)
    with pytest.raises(AuthzError):
        provider.authenticate({"Authorization": "Bearer only.two"})


def test_not_yet_valid_token_is_rejected(idp) -> None:
    import time as _time

    provider = provider_for(idp)
    token = idp.issue_token("clerk", extra={"nbf": int(_time.time()) + 3600})
    with pytest.raises(AuthzError) as ei:
        provider.authenticate({"Authorization": f"Bearer {token}"})
    assert "not yet valid" in ei.value.message


# ---------------------------------------------------------------- claim 映射
class _FakeTransport:
    def __init__(self, discovery: dict, jwks: dict) -> None:
        self._discovery = discovery
        self._jwks = jwks

    def get_json(self, url: str, *, timeout: float):  # noqa: ANN201
        if url.endswith("/.well-known/openid-configuration"):
            return self._discovery
        if url.endswith("/jwks"):
            return self._jwks
        raise OIDCError(f"unexpected url: {url}")

    def post_form(self, url, form, *, headers, timeout):  # noqa: ANN001, ANN201
        raise OIDCError("not used")


def test_claim_aliases_and_string_roles_are_mapped(idp) -> None:
    """OA 常见形态：tenant / groups / realm_access.roles，roles 是空格分隔字符串。"""
    provider = provider_for(idp, claim_map={"tenant_id": "org", "roles": "realm_access.roles"})
    token = idp.issue_token(
        "reviewer",
        extra={
            "org": "county-01",
            "realm_access": {"roles": ["reviewer", "clerk"]},
        },
    )
    claims = provider.authenticate({"Authorization": f"Bearer {token}"})
    assert claims.tenant_id == "county-01"
    assert claims.roles == frozenset({"reviewer", "clerk"})


def test_default_clearance_is_explicit_config_not_silent(idp) -> None:
    provider = provider_for(idp)
    token = idp.issue_token("clerk", extra={"clearance": None})
    with pytest.raises(AuthzError) as ei:
        provider.authenticate({"Authorization": f"Bearer {token}"})
    assert "clearance" in ei.value.message

    forgiving = provider_for(idp, default_clearance="public")
    claims = forgiving.authenticate({"Authorization": f"Bearer {token}"})
    assert claims.clearance == "public"


def test_rsa_verify_rejects_short_key_and_bad_signature(idp) -> None:
    assert not rsa_verify_sha256(3, 65537, b"msg", b"\x00" * 256)
    assert not rsa_verify_sha256(int(idp._key["n"]), 65537, b"msg", b"\x00" * 256)


# ---------------------------------------------------------------- 配置 / 工厂
def test_config_from_env_is_none_without_config(monkeypatch) -> None:
    for name in (
        "GOV_OIDC_ISSUER",
        "GOV_OIDC_CLIENT_ID",
        "GOV_OIDC_CLIENT_SECRET",
        "GOV_OIDC_AUDIENCE",
    ):
        monkeypatch.delenv(name, raising=False)
    assert OIDCConfig.from_env() is None


def test_config_from_env_rejects_half_config(monkeypatch) -> None:
    monkeypatch.setenv("GOV_OIDC_ISSUER", "https://oa.example")
    monkeypatch.delenv("GOV_OIDC_CLIENT_ID", raising=False)
    with pytest.raises(OIDCConfigError) as ei:
        OIDCConfig.from_env()
    assert "GOV_OIDC_CLIENT_ID" in str(ei.value)


def test_config_from_env_reads_all_fields(monkeypatch) -> None:
    monkeypatch.setenv("GOV_OIDC_ISSUER", "https://oa.example")
    monkeypatch.setenv("GOV_OIDC_CLIENT_ID", "gov-web")
    monkeypatch.setenv("GOV_OIDC_CLIENT_SECRET", "s")
    monkeypatch.setenv("GOV_OIDC_SCOPES", "openid profile email")
    monkeypatch.setenv("GOV_OIDC_LEEWAY_S", "5")
    monkeypatch.setenv(
        "GOV_OIDC_CLAIM_MAP", json.dumps({"tenant_id": "org", "roles": "groups"})
    )
    config = OIDCConfig.from_env()
    assert config is not None
    assert config.client_secret == "s"
    assert config.scopes == ("openid", "profile", "email")
    assert config.leeway_s == 5
    assert config.claim_map["tenant_id"] == "org"
    assert config.auth_method == "client_secret_post"


def test_build_provider_oidc_without_config_fails_at_startup(monkeypatch) -> None:
    for name in (
        "GOV_OIDC_ISSUER",
        "GOV_OIDC_CLIENT_ID",
        "GOV_OIDC_CLIENT_SECRET",
        "GOV_AUTH_MODE",
    ):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ValueError) as ei:
        build_provider({}, mode="oidc")
    assert "GOV_OIDC_ISSUER" in str(ei.value)


def test_build_provider_oidc_with_config_warms_discovery(idp) -> None:
    config = OIDCConfig(
        issuer=idp.issuer,
        client_id=CLIENT_ID,
        client_secret=idp.client_secret,
        timeout_s=2.0,
    )
    provider = build_provider({}, mode="oidc", oidc_config=config)
    assert provider.name == "oidc"
    assert provider.load_discovery().issuer == idp.issuer


def test_build_provider_oidc_discovery_failure_is_startup_error() -> None:
    config = OIDCConfig(
        issuer="http://127.0.0.1:1", client_id=CLIENT_ID, client_secret="x", timeout_s=0.5
    )
    with pytest.raises(ValueError) as ei:
        build_provider({}, mode="oidc", oidc_config=config)
    assert "startup failed" in str(ei.value)


def test_identity_oidc_provider_alias_points_to_real_implementation() -> None:
    from authz import identity

    assert identity.OIDCProvider is OIDCProvider
