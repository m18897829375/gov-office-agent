"""鉴权（M6 静态 key stub + T34 可插拔身份 Provider；P1-02 接 OIDC；契约见 08 §4）。

规则：
- `Authorization: Bearer <token>`：
  - `GOV_AUTH_MODE=static`（默认）→ 在 `GOV_API_KEYS`（JSON: key -> claim）里查；
  - `GOV_AUTH_MODE=hmac` → 用 `authz.identity.HMACTokenProvider` 验 HS256 令牌；
  - `GOV_AUTH_MODE=oidc`（P1-02）→ 用 `authz.oidc.OIDCProvider` 验 RS256 令牌
    （discovery/JWKS 在应用启动期加载；坏 token/未知 issuer → 401）；
- `GOV_API_DEV_SUBJECT=1` 时额外允许 `X-Subject-JSON` 直传（**默认关闭**，仅开发/测试，
  响应头会带 `X-Auth-Mode: dev`）；
- 无凭证/坏令牌 → 401；凭证明文只在 env 里，不进日志（本模块不打印）。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, Mapping

from authz.identity import (
    AuthzError,
    IdentityProvider,
    PrincipalClaims,
    claims_for_subject,
)
from gov_harness.models import Clearance, Subject

from .errors import ApiError

CLEARANCE_RANK: dict[str, int] = {
    "public": 0,
    "internal": 1,
    "sensitive": 2,
    "secret": 3,
}


@dataclass(frozen=True)
class Principal:
    subject: Subject
    key_id: str | None = None
    #: `static` / `hmac` / `oidc` / `dev`（由 Provider 决定，响应头 `X-Auth-Mode` 用它）
    auth_method: str = "static"

    @property
    def clearance_rank(self) -> int:
        return CLEARANCE_RANK[self.subject.clearance.value]

    def has_any_role(self, roles: tuple[str, ...] | list[str] | set[str]) -> bool:
        return bool(self.subject.roles & set(roles))

    def to_dict(self) -> dict[str, Any]:
        return {
            "user_id": self.subject.user_id,
            "tenant_id": self.subject.tenant_id,
            "roles": sorted(self.subject.roles),
            "clearance": self.subject.clearance.value,
            "key_id": self.key_id,
            "auth_method": self.auth_method,
        }


def subject_from_mapping(raw: Mapping[str, Any]) -> Subject:
    """把声明映射成 Subject；字段不全/非法一律 401（不静默补默认值）。"""
    try:
        user_id = str(raw["user_id"])
        tenant_id = str(raw.get("tenant_id") or "default")
        roles = raw.get("roles") or []
        if not isinstance(roles, (list, tuple, set)) or not all(isinstance(r, str) for r in roles):
            raise ValueError("roles must be a list of strings")
        clearance = Clearance(str(raw.get("clearance") or "internal"))
    except KeyError as exc:
        raise ApiError("unauthenticated", f"missing claim: {exc.args[0]}") from exc
    except (TypeError, ValueError) as exc:
        raise ApiError("unauthenticated", f"invalid claim: {exc}") from exc
    if not user_id.strip():
        raise ApiError("unauthenticated", "empty user_id")
    if not roles:
        raise ApiError("unauthenticated", "empty roles")
    return Subject(
        user_id=user_id,
        tenant_id=tenant_id,
        roles=frozenset(str(r) for r in roles),
        clearance=clearance,
    )


def load_keys(raw: str | None) -> dict[str, Mapping[str, Any]]:
    """解析 `GOV_API_KEYS`；空值返回空表（= 没有可用静态 key）。非法 JSON 直接报错。"""
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"GOV_API_KEYS is not valid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("GOV_API_KEYS must be a JSON object of key -> claims")
    out: dict[str, Mapping[str, Any]] = {}
    for key, claims in parsed.items():
        if not isinstance(claims, dict):
            raise ValueError(f"GOV_API_KEYS[{key!r}] must be an object")
        out[str(key)] = claims
    return out


def dev_subject_enabled(explicit: bool | None = None) -> bool:
    if explicit is not None:
        return explicit
    return os.environ.get("GOV_API_DEV_SUBJECT", "").strip() == "1"


def _principal_from_claims(claims: PrincipalClaims) -> Principal:
    """PrincipalClaims → API 的 Principal（Subject 构造在这里统一收口）。"""
    subject = subject_from_mapping(claims_for_subject(claims))
    return Principal(subject=subject, key_id=claims.key_id, auth_method=claims.auth_method)


def authenticate(
    *,
    authorization: str | None,
    dev_subject_header: str | None,
    keys: Mapping[str, Mapping[str, Any]],
    dev_subject: bool,
    provider: IdentityProvider | None = None,
) -> Principal:
    """从请求头解析主体；失败统一 401（不区分"没给"和"给错"，防枚举）。

    `provider` 给出时走 Provider（static/hmac/oidc）；否则保持 M6 的静态 key 老路径
    （两者语义一致，老路径仅为兼容既有测试与装配）。
    """
    if dev_subject and dev_subject_header:
        try:
            claims = json.loads(dev_subject_header)
        except json.JSONDecodeError as exc:
            raise ApiError("invalid_request", "X-Subject-JSON is not valid JSON") from exc
        if not isinstance(claims, dict):
            raise ApiError("invalid_request", "X-Subject-JSON must be an object")
        return Principal(subject=subject_from_mapping(claims), key_id="dev-header", auth_method="dev")

    if provider is not None:
        headers: dict[str, str] = {}
        if authorization is not None:
            headers["Authorization"] = authorization
        try:
            return _principal_from_claims(provider.authenticate(headers))
        except AuthzError as exc:
            raise ApiError(exc.code, exc.message, dict(exc.details)) from exc
        except NotImplementedError as exc:  # OIDC 未实现：fail-closed
            raise ApiError("unauthenticated", f"identity provider unavailable: {exc}") from exc

    if not authorization or not authorization.startswith("Bearer "):
        raise ApiError("unauthenticated", "missing bearer token")
    token = authorization[len("Bearer ") :].strip()
    if not token:
        raise ApiError("unauthenticated", "empty bearer token")
    claims = keys.get(token)
    if claims is None:
        raise ApiError("unauthenticated", "unknown api key")
    return Principal(subject=subject_from_mapping(claims), key_id=token[:4] + "***", auth_method="static")


def clearance_for_task(raw: str | None) -> Clearance:
    try:
        return Clearance(str(raw or "internal"))
    except ValueError as exc:
        raise ApiError("internal", f"corrupt task clearance: {raw!r}") from exc
