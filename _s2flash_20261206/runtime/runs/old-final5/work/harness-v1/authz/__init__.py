"""身份适配层（T34）：凭据 → PrincipalClaims → Subject。

对外只暴露 `authz.identity` 里的东西；API 层通过 `api.auth` 使用。
"""

from .identity import (  # noqa: F401
    CLEARANCES,
    AuthzError,
    HMACTokenProvider,
    IdentityProvider,
    OIDCProvider,
    PrincipalClaims,
    StaticKeyProvider,
    build_provider,
    claims_for_subject,
    claims_from_payload,
    issue_hs256,
    sign_hs256,
)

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
