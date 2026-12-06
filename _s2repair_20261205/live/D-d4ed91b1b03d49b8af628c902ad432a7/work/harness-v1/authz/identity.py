#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""身份适配层（T34）：凭据 → Principal → Subject。

设计要点（与 T1 的 E 子系统判定对齐）：

- **默认 Provider = 静态 key**（`StaticKeyProvider`），与 M6 的 `GOV_API_KEYS` 完全兼容，
  保持既有 4xx/2xx 语义不变；
- **`HMACTokenProvider`**：标准库实现的 **HS256 紧凑令牌**（三段 `header.payload.signature`），
  校验签名、`exp`/`nbf`、`iss`/`aud`，**不引入 PyJWT**；
- **`OIDCProvider`（P1-02 已实现）**：OIDC 授权码流 + RS256/JWKS（标准库实现），
  代码在 `authz/oidc.py`；`build_provider(mode="oidc")` 缺配置时**启动期**报错（fail-closed），
  配置齐全时在启动期完成 discovery（连接失败同样启动失败）；
- 旧版本本模块内的 `OIDCProvider` 占位类已移除：`authz.identity.OIDCProvider` 通过模块
  `__getattr__` 惰性指向真实实现，保持既有 import 路径兼容；
- 所有校验失败都抛 `AuthzError`，由 API 层统一映射为 401（不区分"没给"和"给错"，防枚举）。

不变量：
1. `PrincipalClaims.user_id` 非空；`tenant_id` 非空（HMAC 模式**必须显式给出**）；
2. `roles` 非空且全为字符串；`clearance` 必须是四个已知值之一；
3. 令牌签名用 `hmac.compare_digest`；`alg` 必须精确等于 `HS256`（`none` 一律拒绝）；
4. 时间校验用可注入的 `now`，测试不依赖真实时钟。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Protocol

CLEARANCES: tuple[str, ...] = ("public", "internal", "sensitive", "secret")

#: 08 §4 的 claim 名 → 内部字段名的别名表（兼容 `sub` / `user_id`、`tenant` / `tenant_id`）
_USER_KEYS = ("sub", "user_id")
_TENANT_KEYS = ("tenant_id", "tenant")


class AuthzError(Exception):
    """身份/凭据错误。`code` 取 API 错误码白名单里的子集。"""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        if code not in ("unauthenticated", "forbidden", "invalid_request"):
            raise ValueError(f"unknown authz error code: {code!r}")
        self.code = code
        self.message = message
        self.details = details or {}
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True)
class PrincipalClaims:
    """已认证主体（还未转成网关的 `Subject`）。"""

    user_id: str
    tenant_id: str
    roles: frozenset[str]
    clearance: str
    auth_method: str
    dept: str | None = None
    key_id: str | None = None
    expires_at: float | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)

    def to_claim_mapping(self) -> dict[str, Any]:
        """给 `api.auth.subject_from_mapping` 用的最小 claim 映射。"""
        return {
            "user_id": self.user_id,
            "tenant_id": self.tenant_id,
            "roles": sorted(self.roles),
            "clearance": self.clearance,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "user_id": self.user_id,
            "tenant_id": self.tenant_id,
            "roles": sorted(self.roles),
            "clearance": self.clearance,
            "dept": self.dept,
            "auth_method": self.auth_method,
            "key_id": self.key_id,
            "expires_at": self.expires_at,
        }


class IdentityProvider(Protocol):
    """凭据 → PrincipalClaims。实现方负责把失败统一成 `AuthzError`。"""

    name: str

    def authenticate(self, headers: Mapping[str, str]) -> PrincipalClaims: ...


# ---------------------------------------------------------------- 公共校验


def _bearer(headers: Mapping[str, str]) -> str:
    raw = headers.get("Authorization") or headers.get("authorization")
    if not raw:
        raise AuthzError("unauthenticated", "missing bearer token")
    if not raw.startswith("Bearer "):
        raise AuthzError("unauthenticated", "authorization must be 'Bearer <token>'")
    token = raw[len("Bearer ") :].strip()
    if not token:
        raise AuthzError("unauthenticated", "empty bearer token")
    return token


def _first(payload: Mapping[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in payload and payload[key] is not None:
            return payload[key]
    return None


def claims_from_payload(
    payload: Mapping[str, Any],
    *,
    auth_method: str,
    key_id: str | None = None,
    require_tenant: bool = True,
    expires_at: float | None = None,
) -> PrincipalClaims:
    """把 claim 字典转成 `PrincipalClaims`；缺字段/非法值一律 `unauthenticated`。"""
    if not isinstance(payload, Mapping):
        raise AuthzError("unauthenticated", "claims must be an object")

    user_id = _first(payload, _USER_KEYS)
    if not isinstance(user_id, str) or not user_id.strip():
        raise AuthzError("unauthenticated", "missing or empty user claim (sub/user_id)")

    tenant = _first(payload, _TENANT_KEYS)
    if tenant is None:
        if require_tenant:
            raise AuthzError("unauthenticated", "missing tenant claim (tenant_id/tenant)")
        tenant = "default"
    if not isinstance(tenant, str) or not tenant.strip():
        raise AuthzError("unauthenticated", "empty tenant claim")

    roles_raw = payload.get("roles")
    if not isinstance(roles_raw, (list, tuple, set)):
        raise AuthzError("unauthenticated", "roles must be a list of strings")
    normalized: list[str] = []
    for item in roles_raw:
        if not isinstance(item, str) or not item.strip():
            raise AuthzError("unauthenticated", "roles must be a non-empty list of strings")
        normalized.append(item.strip())
    roles = frozenset(normalized)
    if not roles:
        raise AuthzError("unauthenticated", "roles must be a non-empty list of strings")

    clearance = payload.get("clearance")
    if not isinstance(clearance, str):
        raise AuthzError("unauthenticated", "missing clearance claim")
    clearance = clearance.strip().lower()
    if clearance not in CLEARANCES:
        raise AuthzError("unauthenticated", f"invalid clearance: {clearance!r}")

    dept = payload.get("dept")
    if dept is not None and not isinstance(dept, str):
        raise AuthzError("unauthenticated", "dept must be a string")

    return PrincipalClaims(
        user_id=user_id.strip(),
        tenant_id=tenant.strip(),
        roles=roles,
        clearance=clearance,
        dept=dept,
        auth_method=auth_method,
        key_id=key_id,
        expires_at=expires_at,
    )


# ---------------------------------------------------------------- 静态 key


class StaticKeyProvider:
    """M6 的静态 key（`GOV_API_KEYS`）：key → claims。默认 Provider。"""

    name = "static"

    def __init__(self, keys: Mapping[str, Mapping[str, Any]]) -> None:
        self._keys = {str(k): v for k, v in keys.items()}

    @property
    def key_count(self) -> int:
        return len(self._keys)

    def authenticate(self, headers: Mapping[str, str]) -> PrincipalClaims:
        token = _bearer(headers)
        claims = self._keys.get(token)
        if claims is None:
            raise AuthzError("unauthenticated", "unknown api key")
        # 静态 key 保留 M6 的宽松口径：缺 tenant 时记 default（兼容既有 fixture）
        return claims_from_payload(
            claims,
            auth_method=self.name,
            key_id=token[:4] + "***",
            require_tenant=False,
        )


# ---------------------------------------------------------------- HS256


def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64u_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    try:
        return base64.urlsafe_b64decode(text + pad)
    except Exception as exc:  # noqa: BLE001 - 任何解码失败都算坏令牌
        raise AuthzError("unauthenticated", f"invalid base64url segment: {exc}") from exc


def _json_segment(raw: bytes, what: str) -> dict[str, Any]:
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AuthzError("unauthenticated", f"invalid {what} JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise AuthzError("unauthenticated", f"{what} must be a JSON object")
    return parsed


def sign_hs256(signing_input: bytes, secret: str) -> bytes:
    return hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()


def issue_hs256(
    claims: Mapping[str, Any],
    secret: str,
    *,
    header: Mapping[str, Any] | None = None,
    now: float | None = None,
    ttl_s: int | None = None,
) -> str:
    """签发 HS256 令牌（测试/开发工具；生产由身份系统签发）。

    `ttl_s` 给出时自动写 `exp`（`now + ttl_s`）。
    """
    payload = dict(claims)
    if ttl_s is not None:
        base = time.time() if now is None else now
        payload.setdefault("exp", int(base + ttl_s))
    head = {"alg": "HS256", "typ": "JWT", **(dict(header or {}))}
    h = _b64u_encode(json.dumps(head, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    p = _b64u_encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signing_input = f"{h}.{p}".encode("ascii")
    sig = _b64u_encode(sign_hs256(signing_input, secret))
    return f"{h}.{p}.{sig}"


class HMACTokenProvider:
    """标准库实现的 HS256 令牌校验（不依赖 PyJWT）。

    校验顺序：结构 → header.alg → 签名 → `exp`/`nbf` → `iss`/`aud` → claims 映射。
    """

    name = "hmac"

    def __init__(
        self,
        secret: str,
        *,
        issuer: str | None = None,
        audience: str | None = None,
        leeway_s: int = 0,
        now: Callable[[], float] | None = None,
        require_exp: bool = True,
    ) -> None:
        if not secret:
            raise ValueError("HMAC secret must be non-empty")
        if leeway_s < 0:
            raise ValueError("leeway_s must be >= 0")
        self._secret = secret
        self._issuer = issuer
        self._audience = audience
        self._leeway = float(leeway_s)
        self._now = now or time.time
        self._require_exp = require_exp

    def _decode(self, token: str) -> tuple[dict[str, Any], dict[str, Any]]:
        parts = token.split(".")
        if len(parts) != 3:
            raise AuthzError("unauthenticated", "token must have 3 segments")
        head_b64, payload_b64, sig_b64 = parts
        head = _json_segment(_b64u_decode(head_b64), "header")
        alg = head.get("alg")
        if alg != "HS256":
            # 明确拒绝 none/RS256 等：不同算法绝不能混用
            raise AuthzError("unauthenticated", f"unsupported alg: {alg!r}")
        signing_input = f"{head_b64}.{payload_b64}".encode("ascii")
        expected = sign_hs256(signing_input, self._secret)
        provided = _b64u_decode(sig_b64)
        if not hmac.compare_digest(expected, provided):
            raise AuthzError("unauthenticated", "signature verification failed")
        payload = _json_segment(_b64u_decode(payload_b64), "payload")
        return head, payload

    def _check_times(self, payload: Mapping[str, Any]) -> float | None:
        now = float(self._now())
        exp_raw = payload.get("exp")
        if exp_raw is None:
            if self._require_exp:
                raise AuthzError("unauthenticated", "missing exp claim")
        else:
            try:
                exp = float(exp_raw)
            except (TypeError, ValueError) as exc:
                raise AuthzError("unauthenticated", "exp must be numeric") from exc
            if now > exp + self._leeway:
                raise AuthzError("unauthenticated", "token expired")
        nbf_raw = payload.get("nbf")
        if nbf_raw is not None:
            try:
                nbf = float(nbf_raw)
            except (TypeError, ValueError) as exc:
                raise AuthzError("unauthenticated", "nbf must be numeric") from exc
            if now + self._leeway < nbf:
                raise AuthzError("unauthenticated", "token not yet valid")
        return None if exp_raw is None else float(exp_raw)

    def authenticate(self, headers: Mapping[str, str]) -> PrincipalClaims:
        token = _bearer(headers)
        _head, payload = self._decode(token)
        expires_at = self._check_times(payload)

        iss = payload.get("iss")
        if self._issuer is not None and iss != self._issuer:
            raise AuthzError("unauthenticated", f"unexpected iss: {iss!r}")
        aud = payload.get("aud")
        if self._audience is not None:
            if isinstance(aud, list):
                ok = self._audience in [str(a) for a in aud]
            else:
                ok = aud == self._audience
            if not ok:
                raise AuthzError("unauthenticated", f"unexpected aud: {aud!r}")

        claims = claims_from_payload(
            payload,
            auth_method=self.name,
            key_id=None,
            require_tenant=True,
            expires_at=expires_at,
        )
        return claims


# ---------------------------------------------------------------- OIDC 惰性导出


def __getattr__(name: str) -> object:
    """`authz.identity.OIDCProvider` → `authz.oidc.OIDCProvider`（惰性，避免循环导入）。

    旧版本这里的占位类已由真实实现取代；保留该名字是为了不破坏既有 import 路径。
    """
    if name == "OIDCProvider":
        from .oidc import OIDCProvider

        return OIDCProvider
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# ---------------------------------------------------------------- 工厂


def build_provider(
    keys: Mapping[str, Mapping[str, Any]] | None = None,
    *,
    mode: str | None = None,
    hmac_secret: str | None = None,
    issuer: str | None = None,
    audience: str | None = None,
    leeway_s: int = 0,
    now: Callable[[], float] | None = None,
    oidc_config: Any | None = None,
    oidc_provider: IdentityProvider | None = None,
) -> IdentityProvider:
    """按模式构建 Provider。默认 static；配置缺失/未知模式一律 fail-closed。

    `oidc` 模式（P1-02）：
    - `oidc_provider` 显式注入时直接使用（测试/内网代理用，不再拉 discovery）；
    - 否则用 `oidc_config`（`authz.oidc.OIDCConfig`）或 `GOV_OIDC_*` 环境变量；
    - 配置齐全后**启动期**拉一次 discovery：连不上/issuer 不匹配 → `OIDCConfigError(ValueError)`。
    """
    resolved = (mode or os.environ.get("GOV_AUTH_MODE") or "static").strip().lower()
    if resolved == "static":
        return StaticKeyProvider(keys or {})
    if resolved == "hmac":
        secret = hmac_secret or os.environ.get("GOV_AUTH_HMAC_SECRET")
        if not secret:
            raise ValueError("GOV_AUTH_MODE=hmac requires GOV_AUTH_HMAC_SECRET")
        return HMACTokenProvider(
            secret,
            issuer=issuer or os.environ.get("GOV_AUTH_ISS") or None,
            audience=audience or os.environ.get("GOV_AUTH_AUD") or None,
            leeway_s=leeway_s,
            now=now,
        )
    if resolved == "oidc":
        from .oidc import OIDCConfig, OIDCConfigError, OIDCProvider

        if oidc_provider is not None:
            return oidc_provider
        try:
            config = oidc_config if oidc_config is not None else OIDCConfig.from_env()
        except OIDCConfigError as exc:
            raise ValueError(f"GOV_AUTH_MODE=oidc config invalid: {exc}") from exc
        if config is None:
            raise ValueError(
                "GOV_AUTH_MODE=oidc requires GOV_OIDC_ISSUER and GOV_OIDC_CLIENT_ID "
                "(or an explicit oidc_config)"
            )
        provider = OIDCProvider(config, now=now)
        try:
            provider.load_discovery()
        except OIDCConfigError as exc:
            raise ValueError(f"GOV_AUTH_MODE=oidc startup failed: {exc}") from exc
        return provider
    raise ValueError(f"unknown GOV_AUTH_MODE: {resolved!r}")


def claims_for_subject(claims: PrincipalClaims) -> dict[str, Any]:
    """把 `PrincipalClaims` 映射成 `gov_harness.models.Subject` 构造参数。

    注意：`roles` 必须是 **list**（`subject_from_mapping` 只接受 list/tuple/set，
    而 `frozenset` 不是 `set` 的子类）。
    """
    return {
        "user_id": claims.user_id,
        "tenant_id": claims.tenant_id,
        "roles": sorted(claims.roles),
        "clearance": claims.clearance,
    }


__all__ = [
    "CLEARANCES",
    "AuthzError",
    "HMACTokenProvider",
    "IdentityProvider",
    "OIDCProvider",
    "PrincipalClaims",
    "StaticKeyProvider",
    "build_provider",
    "claims_for_subject",
    "claims_from_payload",
    "issue_hs256",
    "sign_hs256",
]
