"""T34：身份适配层单测（HS256 令牌 / 静态 key / 工厂 / P1-02 OIDC 入口）。

口径：
- 不用真实时钟：Provider 注入 `now`，令牌显式写 `exp`/`nbf`；
- 不用网络：只跑本地签名与校验（标准库 hmac/hashlib）。
"""

from __future__ import annotations

import base64
import json

import pytest

from authz.identity import (
    AuthzError,
    HMACTokenProvider,
    OIDCProvider,
    StaticKeyProvider,
    build_provider,
    claims_for_subject,
    claims_from_payload,
    issue_hs256,
    sign_hs256,
)

SECRET = "test-secret-do-not-use-in-prod"
NOW = 1_800_000_000.0


def hs_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def base_claims(**overrides):
    claims = {
        "sub": "u-1",
        "tenant_id": "t1",
        "roles": ["clerk"],
        "clearance": "internal",
        "iss": "gov-identity",
        "aud": "gov-api",
        "exp": int(NOW + 600),
    }
    claims.update(overrides)
    return claims


def provider(**kwargs) -> HMACTokenProvider:
    kwargs.setdefault("issuer", "gov-identity")
    kwargs.setdefault("audience", "gov-api")
    kwargs.setdefault("now", lambda: NOW)
    return HMACTokenProvider(SECRET, **kwargs)


# ---------------------------------------------------------------- 正常路径


def test_hs256_valid_token_returns_claims() -> None:
    token = issue_hs256(base_claims(dept="bureau-a"), SECRET)
    claims = provider().authenticate(hs_headers(token))
    assert claims.user_id == "u-1"
    assert claims.tenant_id == "t1"
    assert claims.roles == frozenset({"clerk"})
    assert claims.clearance == "internal"
    assert claims.dept == "bureau-a"
    assert claims.auth_method == "hmac"
    assert claims.expires_at == pytest.approx(NOW + 600)


def test_hs256_accepts_alias_claims_for_user_and_tenant() -> None:
    token = issue_hs256(
        {
            "user_id": "u-2",
            "tenant": "t2",
            "roles": ["admin"],
            "clearance": "secret",
            "iss": "gov-identity",
            "aud": "gov-api",
            "exp": int(NOW + 60),
        },
        SECRET,
    )
    claims = provider().authenticate(hs_headers(token))
    assert (claims.user_id, claims.tenant_id) == ("u-2", "t2")


# ---------------------------------------------------------------- 坏令牌


def test_tampered_payload_is_rejected() -> None:
    token = issue_hs256(base_claims(), SECRET)
    head, payload, sig = token.split(".")
    decoded = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    decoded["roles"] = ["admin"]
    new_payload = (
        base64.urlsafe_b64encode(json.dumps(decoded).encode()).rstrip(b"=").decode()
    )
    with pytest.raises(AuthzError) as ei:
        provider().authenticate(hs_headers(f"{head}.{new_payload}.{sig}"))
    assert ei.value.code == "unauthenticated"
    assert "signature" in ei.value.message


def test_tampered_signature_is_rejected() -> None:
    token = issue_hs256(base_claims(), SECRET)
    head, payload, sig = token.split(".")
    flipped = ("A" if sig[0] != "A" else "B") + sig[1:]
    with pytest.raises(AuthzError) as ei:
        provider().authenticate(hs_headers(f"{head}.{payload}.{flipped}"))
    assert "signature" in ei.value.message


def test_expired_token_is_rejected() -> None:
    token = issue_hs256(base_claims(exp=int(NOW - 10)), SECRET)
    with pytest.raises(AuthzError) as ei:
        provider().authenticate(hs_headers(token))
    assert ei.value.message == "token expired"


def test_expired_within_leeway_is_accepted() -> None:
    token = issue_hs256(base_claims(exp=int(NOW - 5)), SECRET)
    assert provider(leeway_s=10).authenticate(hs_headers(token)).user_id == "u-1"


def test_missing_exp_is_rejected_by_default() -> None:
    claims = base_claims()
    claims.pop("exp")
    token = issue_hs256(claims, SECRET)
    with pytest.raises(AuthzError) as ei:
        provider().authenticate(hs_headers(token))
    assert "exp" in ei.value.message


def test_nbf_in_future_is_rejected() -> None:
    token = issue_hs256(base_claims(nbf=int(NOW + 60)), SECRET)
    with pytest.raises(AuthzError) as ei:
        provider().authenticate(hs_headers(token))
    assert ei.value.message == "token not yet valid"


def test_wrong_issuer_is_rejected() -> None:
    token = issue_hs256(base_claims(iss="someone-else"), SECRET)
    with pytest.raises(AuthzError) as ei:
        provider().authenticate(hs_headers(token))
    assert "iss" in ei.value.message


def test_wrong_audience_is_rejected() -> None:
    token = issue_hs256(base_claims(aud="other-api"), SECRET)
    with pytest.raises(AuthzError) as ei:
        provider().authenticate(hs_headers(token))
    assert "aud" in ei.value.message


def test_alg_none_is_rejected() -> None:
    head = base64.urlsafe_b64encode(json.dumps({"alg": "none", "typ": "JWT"}).encode()).rstrip(b"=").decode()
    payload = base64.urlsafe_b64encode(json.dumps(base_claims()).encode()).rstrip(b"=").decode()
    with pytest.raises(AuthzError) as ei:
        provider().authenticate(hs_headers(f"{head}.{payload}."))
    assert "unsupported alg" in ei.value.message


def test_wrong_secret_is_rejected() -> None:
    token = issue_hs256(base_claims(), "another-secret")
    with pytest.raises(AuthzError) as ei:
        provider().authenticate(hs_headers(token))
    assert "signature" in ei.value.message


def test_missing_tenant_in_hmac_mode_is_rejected() -> None:
    claims = base_claims()
    claims.pop("tenant_id")
    token = issue_hs256(claims, SECRET)
    with pytest.raises(AuthzError) as ei:
        provider().authenticate(hs_headers(token))
    assert "tenant" in ei.value.message


def test_invalid_clearance_is_rejected() -> None:
    token = issue_hs256(base_claims(clearance="top-secret"), SECRET)
    with pytest.raises(AuthzError) as ei:
        provider().authenticate(hs_headers(token))
    assert "clearance" in ei.value.message


def test_empty_roles_is_rejected() -> None:
    token = issue_hs256(base_claims(roles=[]), SECRET)
    with pytest.raises(AuthzError) as ei:
        provider().authenticate(hs_headers(token))
    assert "roles" in ei.value.message


def test_missing_bearer_is_rejected() -> None:
    with pytest.raises(AuthzError) as ei:
        provider().authenticate({})
    assert ei.value.code == "unauthenticated"


def test_malformed_token_segments_is_rejected() -> None:
    with pytest.raises(AuthzError) as ei:
        provider().authenticate(hs_headers("only.two"))
    assert "3 segments" in ei.value.message


# ---------------------------------------------------------------- 静态 key


def test_static_key_maps_claims_and_defaults_tenant() -> None:
    p = StaticKeyProvider({"k1": {"user_id": "u-static", "roles": ["clerk"], "clearance": "public"}})
    claims = p.authenticate(hs_headers("k1"))
    assert claims.user_id == "u-static"
    assert claims.tenant_id == "default"  # 静态 key 保留 M6 宽松口径
    assert claims.auth_method == "static"
    assert claims.key_id == "k1***"


def test_static_unknown_key_is_unauthenticated() -> None:
    p = StaticKeyProvider({"k1": {"user_id": "u", "roles": ["clerk"], "clearance": "public"}})
    with pytest.raises(AuthzError) as ei:
        p.authenticate(hs_headers("nope"))
    assert ei.value.message == "unknown api key"


def test_static_rejects_non_bearer_scheme() -> None:
    p = StaticKeyProvider({"k1": {"user_id": "u", "roles": ["clerk"], "clearance": "public"}})
    with pytest.raises(AuthzError) as ei:
        p.authenticate({"Authorization": "Basic abc"})
    assert "Bearer" in ei.value.message


# ---------------------------------------------------------------- 工厂 / 占位


def test_build_provider_defaults_to_static(monkeypatch) -> None:
    monkeypatch.delenv("GOV_AUTH_MODE", raising=False)
    p = build_provider({"k": {"user_id": "u", "roles": ["clerk"], "clearance": "public"}})
    assert p.name == "static"


def test_build_provider_hmac_requires_secret(monkeypatch) -> None:
    monkeypatch.delenv("GOV_AUTH_HMAC_SECRET", raising=False)
    with pytest.raises(ValueError) as ei:
        build_provider({}, mode="hmac")
    assert "GOV_AUTH_HMAC_SECRET" in str(ei.value)


def test_build_provider_hmac_reads_env(monkeypatch) -> None:
    monkeypatch.setenv("GOV_AUTH_HMAC_SECRET", SECRET)
    monkeypatch.setenv("GOV_AUTH_ISS", "gov-identity")
    monkeypatch.setenv("GOV_AUTH_AUD", "gov-api")
    p = build_provider({}, mode="hmac")
    assert p.name == "hmac"


def test_build_provider_oidc_without_config_fails_closed(monkeypatch) -> None:
    """P1-02：oidc 已实现，但**没配置**时仍是启动期失败（fail-closed 不变）。"""
    monkeypatch.delenv("GOV_OIDC_ISSUER", raising=False)
    monkeypatch.delenv("GOV_OIDC_CLIENT_ID", raising=False)
    with pytest.raises(ValueError) as ei:
        build_provider({}, mode="oidc")
    assert "GOV_OIDC_ISSUER" in str(ei.value)


def test_oidc_provider_requires_explicit_config() -> None:
    """占位类已删除；真实 Provider 必须显式配置（绝不静默放行）。"""
    with pytest.raises(TypeError):
        OIDCProvider()  # type: ignore[call-arg]


def test_unknown_mode_fails_closed() -> None:
    with pytest.raises(ValueError):
        build_provider({}, mode="mutual-tls")


def test_claims_for_subject_maps_roles_and_clearance() -> None:
    claims = claims_from_payload(
        {"sub": "u", "tenant_id": "t", "roles": ["reviewer", "clerk"], "clearance": "SENSITIVE"},
        auth_method="hmac",
    )
    mapped = claims_for_subject(claims)
    # Subject 构造只接受 list/tuple/set；frozenset 不是 set 的子类，必须是 list
    assert mapped["roles"] == ["clerk", "reviewer"]
    assert mapped["clearance"] == "sensitive"


def test_sign_hs256_is_stable_and_matches_issue() -> None:
    token = issue_hs256(base_claims(), SECRET)
    head, payload, sig = token.split(".")
    expected = sign_hs256(f"{head}.{payload}".encode("ascii"), SECRET)
    assert base64.urlsafe_b64encode(expected).rstrip(b"=").decode() == sig
