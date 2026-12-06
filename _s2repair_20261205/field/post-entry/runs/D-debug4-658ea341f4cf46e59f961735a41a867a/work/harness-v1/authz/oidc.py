#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OIDC / OA SSO 可插拔 Provider（P1-02）。

目标：把「OA 统一身份」接到网关的 `Subject`（user_id/tenant_id/roles/clearance），
**不引入任何第三方依赖**（RS256 验签用标准库 `pow` + `hashlib` 实现），离线可测。

覆盖的标准流程：

1. **Discovery**：`{issuer}/.well-known/openid-configuration` → `authorization_endpoint`
   / `token_endpoint` / `jwks_uri`；`issuer` 必须与配置**逐字一致**（防 mix-up）；
2. **授权码流**：`authorization_url()` 生成带 `state`/`nonce` 的登录地址；`exchange_code()`
   用 `code` 换 `access_token` + `id_token`，并校验 `nonce` / `state`；
3. **令牌校验**：只接受 **RS256**（`none`/HS256 一律拒绝），从 JWKS 取 `kid` 对应 RSA 公钥，
   校验签名、`iss`、`aud`、`exp`/`nbf`/`iat`，再从 claim 映射出 `PrincipalClaims`；
4. **fail-closed**：无 token / 坏 token / 未知 issuer / JWKS 不可达 → `AuthzError("unauthenticated")`，
   由 `api/auth.py` 统一映射 401；启动期配置缺失/发现失败 → `OIDCConfigError(ValueError)`。

安全约束（与 `docs/p1-sso.md` 一致）：

- 本模块**不打印**任何令牌/密钥；`key_id` 只保留 `kid:` 公开标识；
- JWKS 有 TTL 缓存，未知 `kid` 时强制刷新一次（支持密钥轮换），仍未知则 401；
- 授权码换 token 时支持 `client_secret_post`（默认）/`client_secret_basic`/public client；
- mock IdP 只在 `tests/mock_idp.py`（测试目录）生成密钥，**绝不进生产路径**。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Protocol

from .identity import (
    AuthzError,
    PrincipalClaims,
    _b64u_decode,
    _bearer,
    _json_segment,
    claims_from_payload,
)

__all__ = [
    "HttpTransport",
    "LoginRequest",
    "OIDCConfig",
    "OIDCConfigError",
    "OIDCDiscovery",
    "OIDCError",
    "OIDCProvider",
    "OIDCTokenSet",
    "UrllibTransport",
    "rsa_verify_sha256",
]

#: PKCS#1 v1.5 + SHA-256 的 DigestInfo 前缀（RFC 8017 §9.2）
_DIGEST_INFO_SHA256 = bytes.fromhex("3031300d060960864801650304020105000420")

#: `claim_map` 的默认值：OA/IdP 只要按这些 claim 名签发即可直接映射
_DEFAULT_CLAIM_MAP: dict[str, str] = {
    "user_id": "sub",
    "tenant_id": "tenant_id",
    "roles": "roles",
    "clearance": "clearance",
    "dept": "dept",
}

#: 常见的租户/角色 claim 别名（Keycloak / 政务 OA 适配）
_TENANT_ALIASES = ("tenant_id", "tenant", "org_id")
_ROLE_ALIASES = ("roles", "groups", "realm_access.roles")


class OIDCError(AuthzError):
    """OIDC 协议/令牌校验失败（按 401 处理，不泄露细节给调用方）。"""

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__("unauthenticated", message, details)


class OIDCConfigError(ValueError):
    """OIDC 配置缺失/非法，或启动期 discovery 失败（fail-closed，启动即失败）。"""


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------
def _env_bool(raw: str | None) -> bool | None:
    if raw is None or not raw.strip():
        return None
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class OIDCConfig:
    """OIDC 客户端配置。

    `issuer`/`client_id` 必填；`audience` 缺省等于 `client_id`。
    `claim_map` 可把 OA 的 claim 名换成网关口径（键固定为 user_id/tenant_id/roles/
    clearance/dept，值是 claim 名，支持 `a.b` 形式的嵌套路径）。
    """

    issuer: str
    client_id: str
    client_secret: str | None = None
    audience: str | None = None
    redirect_uri: str | None = None
    scopes: tuple[str, ...] = ("openid", "profile")
    discovery_url: str | None = None
    leeway_s: int = 60
    timeout_s: float = 5.0
    jwks_cache_s: int = 300
    token_endpoint_auth_method: str = "client_secret_post"
    claim_map: Mapping[str, str] = field(default_factory=lambda: dict(_DEFAULT_CLAIM_MAP))
    default_clearance: str | None = None
    require_nonce: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.issuer, str) or not self.issuer.strip():
            raise OIDCConfigError("oidc issuer must be a non-empty URL")
        if not self.issuer.startswith(("http://", "https://")):
            raise OIDCConfigError("oidc issuer must be an http(s) URL")
        if not isinstance(self.client_id, str) or not self.client_id.strip():
            raise OIDCConfigError("oidc client_id must be non-empty")
        if self.leeway_s < 0:
            raise OIDCConfigError("oidc leeway_s must be >= 0")
        if self.timeout_s <= 0:
            raise OIDCConfigError("oidc timeout_s must be > 0")
        if self.jwks_cache_s < 0:
            raise OIDCConfigError("oidc jwks_cache_s must be >= 0")
        method = str(self.token_endpoint_auth_method or "").strip().lower()
        if method not in ("client_secret_post", "client_secret_basic", "none"):
            raise OIDCConfigError(
                "oidc token_endpoint_auth_method must be client_secret_post/"
                "client_secret_basic/none"
            )
        if method != "none" and not self.client_secret:
            raise OIDCConfigError(
                f"oidc token_endpoint_auth_method={method} requires client_secret"
            )
        if self.default_clearance is not None:
            allowed = ("public", "internal", "sensitive", "secret")
            if self.default_clearance.strip().lower() not in allowed:
                raise OIDCConfigError(
                    f"oidc default_clearance invalid: {self.default_clearance!r}"
                )
        unknown = set(self.claim_map) - set(_DEFAULT_CLAIM_MAP)
        if unknown:
            raise OIDCConfigError(f"oidc claim_map has unknown keys: {sorted(unknown)}")

    @property
    def effective_audience(self) -> str:
        return str(self.audience or self.client_id)

    @property
    def effective_discovery_url(self) -> str:
        if self.discovery_url:
            return str(self.discovery_url)
        return self.issuer.rstrip("/") + "/.well-known/openid-configuration"

    @property
    def auth_method(self) -> str:
        return str(self.token_endpoint_auth_method or "").strip().lower()

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "OIDCConfig | None":
        """从环境变量构造；完全没配置返回 None，配了一半则报错（不静默半配）。"""
        source = env if env is not None else os.environ

        def get(name: str) -> str | None:
            raw = source.get(name)
            if raw is None or not str(raw).strip():
                return None
            return str(raw).strip()

        issuer = get("GOV_OIDC_ISSUER")
        client_id = get("GOV_OIDC_CLIENT_ID")
        if not issuer and not client_id:
            return None
        if not issuer or not client_id:
            raise OIDCConfigError(
                "GOV_AUTH_MODE=oidc requires both GOV_OIDC_ISSUER and GOV_OIDC_CLIENT_ID"
            )
        secret = get("GOV_OIDC_CLIENT_SECRET")
        method = get("GOV_OIDC_TOKEN_AUTH_METHOD") or (
            "client_secret_post" if secret else "none"
        )
        claim_map = dict(_DEFAULT_CLAIM_MAP)
        raw_map = get("GOV_OIDC_CLAIM_MAP")
        if raw_map:
            try:
                parsed = json.loads(raw_map)
            except json.JSONDecodeError as exc:
                raise OIDCConfigError(f"GOV_OIDC_CLAIM_MAP is not valid JSON: {exc}") from exc
            if not isinstance(parsed, dict):
                raise OIDCConfigError("GOV_OIDC_CLAIM_MAP must be a JSON object")
            if set(parsed) - set(_DEFAULT_CLAIM_MAP):
                raise OIDCConfigError(
                    "GOV_OIDC_CLAIM_MAP keys must be a subset of "
                    f"{sorted(_DEFAULT_CLAIM_MAP)}"
                )
            claim_map.update({str(k): str(v) for k, v in parsed.items()})
        scopes = get("GOV_OIDC_SCOPES")
        try:
            leeway = int(get("GOV_OIDC_LEEWAY_S") or 60)
            cache = int(get("GOV_OIDC_JWKS_CACHE_S") or 300)
            timeout = float(get("GOV_OIDC_TIMEOUT_S") or 5.0)
        except ValueError as exc:
            raise OIDCConfigError(f"oidc numeric env invalid: {exc}") from exc
        require_nonce = _env_bool(get("GOV_OIDC_REQUIRE_NONCE"))
        return cls(
            issuer=issuer,
            client_id=client_id,
            client_secret=secret,
            audience=get("GOV_OIDC_AUDIENCE") or client_id,
            redirect_uri=get("GOV_OIDC_REDIRECT_URI"),
            scopes=tuple(scopes.split()) if scopes else ("openid", "profile"),
            discovery_url=get("GOV_OIDC_DISCOVERY_URL"),
            leeway_s=leeway,
            timeout_s=timeout,
            jwks_cache_s=cache,
            token_endpoint_auth_method=str(method).lower(),
            claim_map=claim_map,
            default_clearance=get("GOV_OIDC_DEFAULT_CLEARANCE"),
            require_nonce=True if require_nonce is None else require_nonce,
        )


# ---------------------------------------------------------------------------
# HTTP 传输（可注入，测试可用假传输；生产只用 urllib）
# ---------------------------------------------------------------------------
class HttpTransport(Protocol):
    def get_json(self, url: str, *, timeout: float) -> dict[str, Any]: ...

    def post_form(
        self,
        url: str,
        form: Mapping[str, str],
        *,
        headers: Mapping[str, str],
        timeout: float,
    ) -> dict[str, Any]: ...


def _parse_json_object(raw: bytes, what: str) -> dict[str, Any]:
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OIDCError(f"{what} returned invalid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise OIDCError(f"{what} must return a JSON object")
    return parsed


class UrllibTransport:
    """标准库 HTTP 传输；错误信息只带状态码，不回显响应体（避免夹带凭据）。"""

    def get_json(self, url: str, *, timeout: float) -> dict[str, Any]:
        request = urllib.request.Request(url, headers={"Accept": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=float(timeout)) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            raise OIDCError(f"GET {url} failed: HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise OIDCError(f"GET {url} failed: {type(exc).__name__}") from exc
        return _parse_json_object(raw, "endpoint")

    def post_form(
        self,
        url: str,
        form: Mapping[str, str],
        *,
        headers: Mapping[str, str],
        timeout: float,
    ) -> dict[str, Any]:
        body = urllib.parse.urlencode(dict(form)).encode("utf-8")
        merged = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            **{str(k): str(v) for k, v in headers.items()},
        }
        request = urllib.request.Request(url, data=body, headers=merged, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=float(timeout)) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            # 错误响应体可能含 error 字段，不向上抛出（避免把上游细节/凭据带到 401 文案）
            raise OIDCError(f"POST {url} failed: HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise OIDCError(f"POST {url} failed: {type(exc).__name__}") from exc
        return _parse_json_object(raw, "token endpoint")


# ---------------------------------------------------------------------------
# RS256 验签（纯标准库）
# ---------------------------------------------------------------------------
def rsa_verify_sha256(
    modulus: int, exponent: int, message: bytes, signature: bytes
) -> bool:
    """RSASSA-PKCS1-v1_5 + SHA-256 验签（RFC 8017 §8.2.2）。"""
    if modulus <= 0 or exponent <= 0:
        return False
    k = (modulus.bit_length() + 7) // 8
    if k < len(_DIGEST_INFO_SHA256) + 32 + 11:
        return False
    if len(signature) != k:
        return False
    s = int.from_bytes(signature, "big")
    if s >= modulus:
        return False
    encoded = pow(s, exponent, modulus).to_bytes(k, "big")
    digest_info = _DIGEST_INFO_SHA256 + hashlib.sha256(message).digest()
    padding_len = k - len(digest_info) - 3
    if padding_len < 8:
        return False
    expected = b"\x00\x01" + b"\xff" * padding_len + b"\x00" + digest_info
    return hmac.compare_digest(encoded, expected)


def _b64u_int(text: str) -> int:
    raw = _b64u_decode(text)
    if not raw:
        raise OIDCError("empty base64url integer in JWK")
    return int.from_bytes(raw, "big")


# ---------------------------------------------------------------------------
# Discovery / 令牌
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class OIDCDiscovery:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    end_session_endpoint: str | None = None

    @classmethod
    def from_document(cls, document: Mapping[str, Any]) -> "OIDCDiscovery":
        required = {
            "issuer": "issuer",
            "authorization_endpoint": "authorization_endpoint",
            "token_endpoint": "token_endpoint",
            "jwks_uri": "jwks_uri",
        }
        values: dict[str, str] = {}
        for key in required:
            value = document.get(key)
            if not isinstance(value, str) or not value.strip():
                raise OIDCError(f"discovery document missing {key}")
            values[key] = value.strip()
        session = document.get("end_session_endpoint")
        if session is not None and not isinstance(session, str):
            raise OIDCError("discovery end_session_endpoint must be a string")
        return cls(
            issuer=values["issuer"],
            authorization_endpoint=values["authorization_endpoint"],
            token_endpoint=values["token_endpoint"],
            jwks_uri=values["jwks_uri"],
            end_session_endpoint=session or None,
        )


@dataclass(frozen=True)
class LoginRequest:
    """一次登录跳转的参数；`state`/`nonce` 必须由调用方存进会话（本模块不持久化）。"""

    url: str
    state: str
    nonce: str
    redirect_uri: str | None = None


@dataclass(frozen=True)
class OIDCTokenSet:
    """换到的令牌。`to_dict()` 默认**脱敏**，防止令牌进日志/报告。"""

    access_token: str
    id_token: str | None
    token_type: str
    expires_in: int | None
    scope: str | None
    claims: PrincipalClaims

    def to_dict(self, *, redact: bool = True) -> dict[str, Any]:
        def mask(token: str | None) -> str | None:
            if token is None:
                return None
            if not redact:
                return token
            prefix = token[:12]
            return f"{prefix}…(len={len(token)}, sha256:{hashlib.sha256(token.encode()).hexdigest()[:16]})"

        return {
            "token_type": self.token_type,
            "expires_in": self.expires_in,
            "scope": self.scope,
            "access_token": mask(self.access_token),
            "id_token": mask(self.id_token),
            "claims": self.claims.to_dict(),
        }


# ---------------------------------------------------------------------------
# Provider
# ---------------------------------------------------------------------------
class OIDCProvider:
    """标准 OIDC 授权码流 + RS256 访问令牌校验。

    典型用法（Web）：
        provider = OIDCProvider(OIDCConfig.from_env())
        login = provider.authorization_url(redirect_uri=...)
        # 浏览器跳 login.url；回调校验 state 后：
        tokens = provider.exchange_code(code, redirect_uri=..., nonce=login.nonce,
                                         state=state, expected_state=login.state)
        # 之后每个请求：provider.authenticate({"Authorization": f"Bearer {tokens.access_token}"})

    网关（`api/auth.py`）只用 `authenticate()`，失败统一 `AuthzError` → 401。
    """

    name = "oidc"

    def __init__(
        self,
        config: OIDCConfig,
        *,
        transport: HttpTransport | None = None,
        now: Callable[[], float] | None = None,
        discovery: OIDCDiscovery | None = None,
    ) -> None:
        if not isinstance(config, OIDCConfig):
            raise OIDCConfigError("OIDCProvider requires an OIDCConfig")
        self._config = config
        self._transport = transport or UrllibTransport()
        self._now = now or time.time
        self._discovery = discovery
        self._lock = threading.Lock()
        self._jwks: dict[str, tuple[int, int]] = {}
        self._jwks_fetched_at: float = 0.0

    # -- 只读属性（不暴露 secret） --------------------------------------
    @property
    def config(self) -> OIDCConfig:
        return self._config

    @property
    def issuer(self) -> str:
        return self._config.issuer

    @property
    def discovery(self) -> OIDCDiscovery:
        if self._discovery is None:
            self.load_discovery()
        assert self._discovery is not None
        return self._discovery

    # -- discovery -------------------------------------------------------
    def load_discovery(self) -> OIDCDiscovery:
        """拉取并校验 discovery；失败抛 `OIDCConfigError`（启动期 fail-closed）。"""
        if self._discovery is not None:
            return self._discovery
        url = self._config.effective_discovery_url
        try:
            document = self._transport.get_json(url, timeout=self._config.timeout_s)
            discovery = OIDCDiscovery.from_document(document)
        except OIDCError as exc:
            raise OIDCConfigError(f"oidc discovery failed: {exc}") from exc
        except OIDCConfigError:
            raise
        except Exception as exc:  # noqa: BLE001 - 启动期任何失败都 fail-closed
            raise OIDCConfigError(
                f"oidc discovery failed: {type(exc).__name__}: {exc}"
            ) from exc
        expected = self._config.issuer.rstrip("/")
        actual = discovery.issuer.rstrip("/")
        if actual != expected:
            raise OIDCConfigError(
                f"oidc discovery issuer mismatch: expected {expected!r}, got {actual!r}"
            )
        self._discovery = discovery
        return discovery

    # -- 授权码流 --------------------------------------------------------
    def authorization_url(
        self,
        *,
        redirect_uri: str | None = None,
        state: str | None = None,
        nonce: str | None = None,
        extra: Mapping[str, str] | None = None,
    ) -> LoginRequest:
        """生成登录地址。调用方必须把 `state`/`nonce` 存进会话并在回调时校验。"""
        discovery = self.discovery
        redirect = redirect_uri or self._config.redirect_uri
        state_value = state or secrets.token_urlsafe(24)
        nonce_value = nonce or secrets.token_urlsafe(24)
        params: dict[str, str] = {
            "response_type": "code",
            "client_id": self._config.client_id,
            "scope": " ".join(self._config.scopes),
            "state": state_value,
            "nonce": nonce_value,
        }
        if redirect:
            params["redirect_uri"] = redirect
        for key, value in (extra or {}).items():
            params[str(key)] = str(value)
        url = discovery.authorization_endpoint
        separator = "&" if "?" in url else "?"
        return LoginRequest(
            url=f"{url}{separator}{urllib.parse.urlencode(params)}",
            state=state_value,
            nonce=nonce_value,
            redirect_uri=redirect,
        )

    def exchange_code(
        self,
        code: str,
        *,
        redirect_uri: str | None = None,
        nonce: str | None = None,
        state: str | None = None,
        expected_state: str | None = None,
    ) -> OIDCTokenSet:
        """授权码换令牌；校验 state/nonce，id_token 缺失时至少校验 access_token 本身。"""
        if not isinstance(code, str) or not code.strip():
            raise OIDCError("authorization code must be non-empty")
        if expected_state is not None and state != expected_state:
            raise OIDCError("oidc state mismatch")
        discovery = self.discovery
        redirect = redirect_uri or self._config.redirect_uri
        form: dict[str, str] = {
            "grant_type": "authorization_code",
            "code": code.strip(),
            "client_id": self._config.client_id,
        }
        if redirect:
            form["redirect_uri"] = redirect
        headers: dict[str, str] = {}
        method = self._config.auth_method
        if method == "client_secret_post":
            assert self._config.client_secret is not None
            form["client_secret"] = self._config.client_secret
        elif method == "client_secret_basic":
            assert self._config.client_secret is not None
            raw = f"{self._config.client_id}:{self._config.client_secret}".encode("utf-8")
            headers["Authorization"] = "Basic " + base64.b64encode(raw).decode("ascii")
        try:
            response = self._transport.post_form(
                discovery.token_endpoint,
                form,
                headers=headers,
                timeout=self._config.timeout_s,
            )
        except OIDCError:
            raise
        except Exception as exc:  # noqa: BLE001 - 网络/解析失败一律 401
            raise OIDCError(f"oidc token exchange failed: {type(exc).__name__}") from exc
        if "error" in response:
            # 不回显上游 error_description（可能含内部细节）
            raise OIDCError(f"oidc token endpoint error: {response.get('error')!r}")
        access_token = response.get("access_token")
        if not isinstance(access_token, str) or not access_token:
            raise OIDCError("oidc token response missing access_token")
        id_token = response.get("id_token")
        if id_token is not None and not isinstance(id_token, str):
            raise OIDCError("oidc id_token must be a string")
        token_type = str(response.get("token_type") or "Bearer")
        expires_in = response.get("expires_in")
        if expires_in is not None:
            try:
                expires_in = int(expires_in)
            except (TypeError, ValueError) as exc:
                raise OIDCError("oidc expires_in must be numeric") from exc
        scope = response.get("scope")
        if scope is not None and not isinstance(scope, str):
            raise OIDCError("oidc scope must be a string")
        if id_token:
            claims = self._validate_jwt(
                id_token,
                nonce=nonce,
                require_nonce=self._config.require_nonce,
            )
        else:
            # 没有 id_token 的 IdP：至少校验 access_token 的签名/时效/iss/aud
            claims = self._validate_jwt(access_token)
        return OIDCTokenSet(
            access_token=access_token,
            id_token=id_token,
            token_type=token_type,
            expires_in=expires_in,
            scope=scope,
            claims=claims,
        )

    # -- 网关入口 --------------------------------------------------------
    def authenticate(self, headers: Mapping[str, str]) -> PrincipalClaims:
        token = _bearer(headers)
        return self._validate_jwt(token)

    # -- JWT / JWKS ------------------------------------------------------
    def _validate_jwt(
        self,
        token: str,
        *,
        nonce: str | None = None,
        require_nonce: bool = False,
    ) -> PrincipalClaims:
        parts = token.split(".")
        if len(parts) != 3:
            raise OIDCError("oidc token must have 3 segments")
        header_b64, payload_b64, signature_b64 = parts
        header = _json_segment(_b64u_decode(header_b64), "header")
        alg = header.get("alg")
        if alg != "RS256":
            # 明确拒绝 none / HS256 / RS512：不同算法绝不混用
            raise OIDCError(f"unsupported oidc alg: {alg!r}")
        kid = header.get("kid")
        if kid is not None and not isinstance(kid, str):
            raise OIDCError("oidc token kid must be a string")
        modulus, exponent = self._select_key(kid)
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        signature = _b64u_decode(signature_b64)
        if not rsa_verify_sha256(modulus, exponent, signing_input, signature):
            raise OIDCError("oidc signature verification failed")
        payload = _json_segment(_b64u_decode(payload_b64), "payload")
        expires_at = self._check_standard_claims(payload)
        if require_nonce:
            if not isinstance(nonce, str) or not nonce:
                raise OIDCError("oidc nonce is required for code flow")
            if payload.get("nonce") != nonce:
                raise OIDCError("oidc nonce mismatch")
        elif nonce is not None and payload.get("nonce") not in (None, nonce):
            raise OIDCError("oidc nonce mismatch")
        return self._map_claims(
            payload, key_id=f"kid:{kid}" if kid else "kid:(single)", expires_at=expires_at
        )

    def _check_standard_claims(self, payload: Mapping[str, Any]) -> float | None:
        now = float(self._now())
        leeway = float(self._config.leeway_s)
        issuer = payload.get("iss")
        if issuer != self._config.issuer:
            raise OIDCError(f"unexpected oidc issuer: {issuer!r}")
        audience = payload.get("aud")
        expected_aud = self._config.effective_audience
        if isinstance(audience, str):
            audiences = [audience]
        elif isinstance(audience, list) and all(isinstance(a, str) for a in audience):
            audiences = audience
        else:
            raise OIDCError("oidc aud claim missing or invalid")
        if expected_aud not in audiences:
            raise OIDCError(f"unexpected oidc audience: {audience!r}")
        exp_raw = payload.get("exp")
        if exp_raw is None:
            raise OIDCError("missing oidc exp claim")
        try:
            exp = float(exp_raw)
        except (TypeError, ValueError) as exc:
            raise OIDCError("oidc exp must be numeric") from exc
        if now > exp + leeway:
            raise OIDCError("oidc token expired")
        nbf_raw = payload.get("nbf")
        if nbf_raw is not None:
            try:
                nbf = float(nbf_raw)
            except (TypeError, ValueError) as exc:
                raise OIDCError("oidc nbf must be numeric") from exc
            if now + leeway < nbf:
                raise OIDCError("oidc token not yet valid")
        iat_raw = payload.get("iat")
        if iat_raw is not None:
            try:
                iat = float(iat_raw)
            except (TypeError, ValueError) as exc:
                raise OIDCError("oidc iat must be numeric") from exc
            if iat > now + leeway:
                raise OIDCError("oidc token issued in the future")
        return exp

    def _map_claims(
        self, payload: Mapping[str, Any], *, key_id: str, expires_at: float | None
    ) -> PrincipalClaims:
        claim_map = dict(_DEFAULT_CLAIM_MAP)
        claim_map.update({str(k): str(v) for k, v in self._config.claim_map.items()})

        def pick(name: str, aliases: tuple[str, ...] = ()) -> Any:
            spec = claim_map.get(name, name)
            value = _dig(payload, spec)
            if value is not None:
                return value
            for alias in aliases:
                value = _dig(payload, alias)
                if value is not None:
                    return value
            return None

        roles_raw = pick("roles", _ROLE_ALIASES)
        if isinstance(roles_raw, str):
            roles = [r for r in roles_raw.replace(",", " ").split() if r]
        elif isinstance(roles_raw, (list, tuple, set)):
            roles = list(roles_raw)
        else:
            roles = roles_raw
        clearance = pick("clearance")
        if clearance is None:
            clearance = self._config.default_clearance
        mapped: dict[str, Any] = {
            "user_id": pick("user_id", ("sub", "user_id", "preferred_username")),
            "tenant_id": pick("tenant_id", _TENANT_ALIASES),
            "roles": roles,
            "clearance": str(clearance).strip().lower() if isinstance(clearance, str) else clearance,
        }
        dept = pick("dept")
        if dept is not None:
            mapped["dept"] = dept
        return claims_from_payload(
            mapped,
            auth_method=self.name,
            key_id=key_id,
            require_tenant=True,
            expires_at=expires_at,
        )

    def _select_key(self, kid: str | None) -> tuple[int, int]:
        keys = self._load_jwks()
        if kid is None:
            if len(keys) != 1:
                raise OIDCError("oidc token missing kid and JWKS has multiple keys")
            return next(iter(keys.values()))
        key = keys.get(kid)
        if key is not None:
            return key
        # 密钥轮换：未知 kid 强制刷新一次
        keys = self._load_jwks(force=True)
        key = keys.get(kid)
        if key is None:
            raise OIDCError(f"unknown oidc key id: {kid!r}")
        return key

    def _load_jwks(self, *, force: bool = False) -> dict[str, tuple[int, int]]:
        with self._lock:
            now = float(self._now())
            fresh = (
                self._jwks
                and self._config.jwks_cache_s > 0
                and (now - self._jwks_fetched_at) < self._config.jwks_cache_s
            )
            if fresh and not force:
                return dict(self._jwks)
            discovery = self.discovery
            try:
                document = self._transport.get_json(
                    discovery.jwks_uri, timeout=self._config.timeout_s
                )
            except OIDCError:
                raise
            except Exception as exc:  # noqa: BLE001 - 网络失败 → 401（fail-closed）
                raise OIDCError(f"oidc jwks fetch failed: {type(exc).__name__}") from exc
            raw_keys = document.get("keys")
            if not isinstance(raw_keys, list) or not raw_keys:
                raise OIDCError("oidc jwks document has no keys")
            parsed: dict[str, tuple[int, int]] = {}
            for index, item in enumerate(raw_keys):
                if not isinstance(item, Mapping):
                    continue
                if item.get("kty") != "RSA":
                    continue
                use = item.get("use")
                if use is not None and use != "sig":
                    continue
                alg = item.get("alg")
                if alg is not None and alg != "RS256":
                    continue
                n_raw = item.get("n")
                e_raw = item.get("e")
                if not isinstance(n_raw, str) or not isinstance(e_raw, str):
                    continue
                kid = item.get("kid")
                key_id = str(kid) if isinstance(kid, str) and kid else f"key-{index}"
                try:
                    modulus = _b64u_int(n_raw)
                    exponent = _b64u_int(e_raw)
                except OIDCError:
                    continue
                if modulus.bit_length() < 2048 or exponent < 3:
                    continue
                parsed[key_id] = (modulus, exponent)
            if not parsed:
                raise OIDCError("oidc jwks has no usable RS256 signing key")
            self._jwks = parsed
            self._jwks_fetched_at = now
            return dict(parsed)


def _dig(payload: Mapping[str, Any], path: str) -> Any:
    """取 claim：支持 `a.b` 嵌套路径；空路径返回 None。"""
    current: Any = payload
    for part in str(path).split("."):
        if not isinstance(current, Mapping) or part not in current:
            return None
        current = current[part]
    return current
