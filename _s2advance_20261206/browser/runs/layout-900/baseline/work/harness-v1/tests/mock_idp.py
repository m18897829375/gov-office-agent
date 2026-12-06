#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""最小 mock OIDC IdP（**仅测试**，禁止生产启用）。

只实现 P1-02 离线验收需要的四个端点：

- `GET /.well-known/openid-configuration`
- `GET /jwks`
- `GET /authorize`（`login_hint` 直接选人，模拟"OA 已登录/SSO 门户"）
- `POST /token`（授权码换 access_token + id_token）

设计约束：

- RSA 密钥在**测试进程内**生成（纯标准库），不落盘、不打印、不进 git；
- 授权码一次性、60 秒过期；`state` 原样回传；`nonce` 写进 id_token；
- 只支持 RS256（与 `authz/oidc.py` 对齐）；不实现 refresh/logout/consent；
- 每个请求路径都记进 `request_log`，用于证据（不含 token/secret）。
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
import time
import urllib.parse
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Mapping

# PKCS#1 v1.5 + SHA-256 DigestInfo（与 authz/oidc.py 保持一致）
_DIGEST_INFO_SHA256 = bytes.fromhex("3031300d060960864801650304020105000420")
_CODE_TTL_S = 60.0

__all__ = ["MockIdP", "MockUser", "generate_rsa_key"]


def _b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _int_to_b64u(value: int) -> str:
    length = max(1, (value.bit_length() + 7) // 8)
    return _b64u(value.to_bytes(length, "big"))


def _is_probable_prime(n: int, rounds: int = 24) -> bool:
    if n < 2:
        return False
    small = (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37)
    for prime in small:
        if n % prime == 0:
            return n == prime
    d = n - 1
    r = 0
    while d % 2 == 0:
        d //= 2
        r += 1
    for _ in range(rounds):
        a = secrets.randbelow(n - 3) + 2
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _generate_prime(bits: int) -> int:
    while True:
        candidate = secrets.randbits(bits) | (1 << (bits - 1)) | 1
        if _is_probable_prime(candidate):
            return candidate


def generate_rsa_key(bits: int = 2048) -> dict[str, Any]:
    """生成测试用 RSA 密钥（n/e/d），只在内存里，不写盘。

    强制模数**恰好** `bits` 位（两个 1024-bit 素数相乘有一半概率是 2047 位；
    `authz.oidc` 会拒绝 <2048 位的 JWKS 密钥，所以这里必须补足）。
    """
    if bits < 2048:
        raise ValueError("mock IdP requires >= 2048-bit RSA keys")
    e = 65537
    while True:
        p = _generate_prime(bits // 2)
        q = _generate_prime(bits // 2)
        if p == q:
            continue
        n = p * q
        if n.bit_length() != bits:
            continue
        phi = (p - 1) * (q - 1)
        if phi % e == 0:
            continue
        d = pow(e, -1, phi)
        return {"n": n, "e": e, "d": d, "bits": n.bit_length()}


def _sign_rs256(message: bytes, key: Mapping[str, Any]) -> bytes:
    digest_info = _DIGEST_INFO_SHA256 + hashlib.sha256(message).digest()
    k = (int(key["n"]).bit_length() + 7) // 8
    padding = k - len(digest_info) - 3
    if padding < 8:
        raise ValueError("RSA key too small")
    encoded = b"\x00\x01" + b"\xff" * padding + b"\x00" + digest_info
    signature = pow(int.from_bytes(encoded, "big"), int(key["d"]), int(key["n"]))
    return signature.to_bytes(k, "big")


def _jwt(claims: Mapping[str, Any], key: Mapping[str, Any], kid: str) -> str:
    header = {"alg": "RS256", "typ": "JWT", "kid": kid}
    head_b64 = _b64u(json.dumps(header, separators=(",", ":"), sort_keys=True).encode())
    payload_b64 = _b64u(json.dumps(dict(claims), separators=(",", ":"), sort_keys=True).encode())
    signature = _sign_rs256(f"{head_b64}.{payload_b64}".encode("ascii"), key)
    return f"{head_b64}.{payload_b64}.{_b64u(signature)}"


@dataclass(frozen=True)
class MockUser:
    username: str
    user_id: str
    tenant_id: str
    roles: tuple[str, ...]
    clearance: str
    dept: str | None = None


DEFAULT_USERS: tuple[MockUser, ...] = (
    MockUser("clerk", "oa-1001", "t1", ("clerk",), "public", "办公室"),
    MockUser("reviewer", "oa-2001", "t1", ("reviewer",), "internal", "法规处"),
    MockUser("admin", "oa-9001", "t1", ("admin",), "sensitive", "信息中心"),
    MockUser("clerk-t2", "oa-1002", "t2", ("clerk",), "public", "二分局"),
    # 仅用于"高密级但越权"的审计证据（secret 密级 → deny-secret-any 规则）
    MockUser("secret-reviewer", "oa-2002", "t1", ("reviewer",), "secret", "机要室"),
)


@dataclass
class _Code:
    user: MockUser
    nonce: str | None
    redirect_uri: str
    client_id: str
    expires_at: float
    used: bool = False


class MockIdP:
    """进程内 HTTP IdP。`start()` 后可拿 `base_url` 配 `OIDCConfig(issuer=...)`。"""

    def __init__(
        self,
        *,
        users: tuple[MockUser, ...] = DEFAULT_USERS,
        client_id: str = "gov-web",
        client_secret: str = "mock-client-secret",
        token_ttl_s: int = 600,
    ) -> None:
        self.users = {user.username: user for user in users}
        self.client_id = client_id
        self.client_secret = client_secret
        self.token_ttl_s = int(token_ttl_s)
        self._key = generate_rsa_key(2048)
        self._kid = "mock-kid-1"
        self._codes: dict[str, _Code] = {}
        self._lock = threading.Lock()
        self.request_log: list[tuple[str, str]] = []
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.base_url = ""

    # -- 生命周期 --------------------------------------------------------
    @property
    def issuer(self) -> str:
        return self.base_url

    @property
    def jwks_uri(self) -> str:
        return self.base_url + "/jwks"

    def start(self) -> "MockIdP":
        handler = _make_handler(self)
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self._httpd.daemon_threads = True
        self.base_url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def __enter__(self) -> "MockIdP":
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()

    # -- 令牌签发（测试可直接用它造坏 token） ----------------------------
    def issue_token(
        self,
        user: MockUser | str,
        *,
        nonce: str | None = None,
        iss: str | None = None,
        aud: str | None = None,
        exp_offset_s: int = 0,
        kid: str | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> str:
        target = self.users[user] if isinstance(user, str) else user
        now = int(time.time())
        claims: dict[str, Any] = {
            "iss": iss or self.issuer,
            "aud": aud or self.client_id,
            "sub": target.user_id,
            "iat": now,
            "exp": now + self.token_ttl_s + int(exp_offset_s),
            "tenant_id": target.tenant_id,
            "roles": list(target.roles),
            "clearance": target.clearance,
            "dept": target.dept,
            "preferred_username": target.username,
            "jti": secrets.token_hex(8),
        }
        if nonce is not None:
            claims["nonce"] = nonce
        if extra:
            claims.update({str(k): v for k, v in extra.items()})
        return _jwt(claims, self._key, kid or self._kid)

    def public_jwk(self) -> dict[str, Any]:
        return {
            "kty": "RSA",
            "kid": self._kid,
            "use": "sig",
            "alg": "RS256",
            "n": _int_to_b64u(int(self._key["n"])),
            "e": _int_to_b64u(int(self._key["e"])),
        }

    # -- 授权码 ----------------------------------------------------------
    def issue_code(
        self, user: MockUser, *, nonce: str | None, redirect_uri: str, client_id: str
    ) -> str:
        code = secrets.token_urlsafe(24)
        with self._lock:
            self._codes[code] = _Code(
                user=user,
                nonce=nonce,
                redirect_uri=redirect_uri,
                client_id=client_id,
                expires_at=time.time() + _CODE_TTL_S,
            )
        return code

    def redeem_code(self, code: str) -> _Code | None:
        with self._lock:
            entry = self._codes.get(code)
            if entry is None or entry.used or time.time() > entry.expires_at:
                return None
            entry.used = True
            return entry


class _Handler(BaseHTTPRequestHandler):
    idp: MockIdP

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - 覆盖基类
        # 测试里不写 stderr/日志；请求记录由 idp.request_log 承担（不含凭据）
        return

    # -- 工具 ------------------------------------------------------------
    def _json(self, status: int, payload: Mapping[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, location: str) -> None:
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _form(self) -> dict[str, str]:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode("utf-8") if length else ""
        parsed = urllib.parse.parse_qs(raw, keep_blank_values=True)
        return {key: values[-1] for key, values in parsed.items()}

    def _basic_client(self) -> tuple[str | None, str | None]:
        header = self.headers.get("Authorization") or ""
        if not header.startswith("Basic "):
            return None, None
        try:
            raw = base64.b64decode(header[len("Basic ") :]).decode("utf-8")
        except Exception:  # noqa: BLE001
            return None, None
        client_id, _, secret = raw.partition(":")
        return client_id, secret

    # -- 路由 ------------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 接口
        parsed = urllib.parse.urlsplit(self.path)
        self.idp.request_log.append(("GET", parsed.path))
        if parsed.path == "/.well-known/openid-configuration":
            self._json(
                200,
                {
                    "issuer": self.idp.issuer,
                    "authorization_endpoint": self.idp.base_url + "/authorize",
                    "token_endpoint": self.idp.base_url + "/token",
                    "jwks_uri": self.idp.jwks_uri,
                    "response_types_supported": ["code"],
                    "subject_types_supported": ["public"],
                    "id_token_signing_alg_values_supported": ["RS256"],
                    "scopes_supported": ["openid", "profile"],
                    "token_endpoint_auth_methods_supported": [
                        "client_secret_post",
                        "client_secret_basic",
                    ],
                },
            )
            return
        if parsed.path == "/jwks":
            self._json(200, {"keys": [self.idp.public_jwk()]})
            return
        if parsed.path == "/authorize":
            self._authorize(urllib.parse.parse_qs(parsed.query, keep_blank_values=True))
            return
        self._json(404, {"error": "not_found"})

    def _authorize(self, query: Mapping[str, list[str]]) -> None:
        def one(name: str) -> str:
            return (query.get(name) or [""])[-1]

        client_id = one("client_id")
        redirect_uri = one("redirect_uri")
        response_type = one("response_type")
        login_hint = one("login_hint")
        state = one("state")
        nonce = one("nonce") or None
        if client_id != self.idp.client_id:
            self._json(400, {"error": "invalid_client"})
            return
        if response_type != "code":
            self._json(400, {"error": "unsupported_response_type"})
            return
        if not redirect_uri.startswith(("http://127.0.0.1", "http://localhost")):
            self._json(400, {"error": "invalid_redirect_uri"})
            return
        user = self.idp.users.get(login_hint)
        if user is None:
            self._json(400, {"error": "login_required"})
            return
        code = self.idp.issue_code(
            user, nonce=nonce, redirect_uri=redirect_uri, client_id=client_id
        )
        params: dict[str, str] = {"code": code}
        if state:
            params["state"] = state
        separator = "&" if "?" in redirect_uri else "?"
        self._redirect(redirect_uri + separator + urllib.parse.urlencode(params))

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 接口
        parsed = urllib.parse.urlsplit(self.path)
        self.idp.request_log.append(("POST", parsed.path))
        if parsed.path != "/token":
            self._json(404, {"error": "not_found"})
            return
        form = self._form()
        basic_id, basic_secret = self._basic_client()
        client_id = form.get("client_id") or basic_id
        client_secret = form.get("client_secret") or basic_secret
        if client_id != self.idp.client_id or client_secret != self.idp.client_secret:
            self._json(401, {"error": "invalid_client"})
            return
        if form.get("grant_type") != "authorization_code":
            self._json(400, {"error": "unsupported_grant_type"})
            return
        code = form.get("code") or ""
        entry = self.idp.redeem_code(code)
        if entry is None:
            self._json(400, {"error": "invalid_grant"})
            return
        if form.get("redirect_uri") != entry.redirect_uri:
            self._json(400, {"error": "invalid_grant"})
            return
        access_token = self.idp.issue_token(
            entry.user, nonce=None, extra={"scope": "openid profile"}
        )
        id_token = self.idp.issue_token(entry.user, nonce=entry.nonce)
        self._json(
            200,
            {
                "access_token": access_token,
                "id_token": id_token,
                "token_type": "Bearer",
                "expires_in": self.idp.token_ttl_s,
                "scope": "openid profile",
            },
        )


def _make_handler(idp: MockIdP) -> type[_Handler]:
    return type("Handler", (_Handler,), {"idp": idp})
