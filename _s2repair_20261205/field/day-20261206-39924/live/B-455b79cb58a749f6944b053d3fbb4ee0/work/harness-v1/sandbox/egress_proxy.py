#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Egress proxy v0：域名 allowlist + 私网/元数据阻断（T39）。

为什么需要它
------------
E142（对比实验 H）的结论是：**出网控制不能依赖宿主网络策略**。T36 的 L1
`egressCheck` 只是**参数级启发式**（挡"模型把 URL 塞进参数"），挡不住"工具自己
出网"。本模块补网络层：工具通过 ``HTTP_PROXY`` / ``HTTPS_PROXY`` 走它，代理在
**解析前**查 allowlist、**解析后**校验所有 IP 必须是公网、并永远拒绝云元数据地址。

判定顺序（固定）
----------------
1. 规范化主机名（去 scheme / userinfo / 端口 / 末尾点，转小写）；
2. **allowlist**（精确或 ``*.suffix``，通配只匹配子域，不匹配 apex）——未命中即 deny；
3. **端口白名单**（默认 80/443）；
4. DNS 解析；
5. 所有解析结果：元数据地址 → deny；非公网地址（私网/回环/链路本地/保留/CGNAT）
   → deny（``--allow-private-for-test`` 仅供本机测试，且**不解除元数据阻断**）。

能力边界（不要在文档里夸大）
--------------------------
* 只处理 TCP；**不代理 UDP/ICMP**。
* HTTP 只支持绝对 URI 与 CONNECT 隧道；**不终结 TLS**，因此看不到 HTTPS 内容。
* DNS rebinding：解析后逐 IP 校验可挡住"先给公网再切私网"的常见变体，但无法挡住
  代理自身与目标之间的中间人；生产仍需目标主机防火墙兜底。
* 不做用户认证：只监听回环地址，生产应由 systemd/容器网络限制来源。
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import select
import socket
import sys
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import yaml

DEFAULT_PORTS: tuple[int, ...] = (80, 443)
MAX_HEADER_BYTES = 64 * 1024
CHUNK = 64 * 1024

# 云元数据地址：**任何情况下**都拒绝（即使 allowlist 里被误写、即使 --allow-private-for-test）。
METADATA_IPS: frozenset[str] = frozenset(
    {
        "169.254.169.254",  # AWS / GCP / Azure / 阿里云通用
        "169.254.170.2",  # AWS ECS task metadata
        "100.100.100.200",  # 阿里云
        "fd00:ec2::254",  # AWS IPv6
    }
)

_HOST_CHARS = re.compile(r"^[a-z0-9\.\-_\[\]:]+$")


# ---------------------------------------------------------------------------
# 主机名与 allowlist
# ---------------------------------------------------------------------------


def normalize_host(raw: str | None) -> str | None:
    """把 ``host[:port]`` / URL / ``[v6]:port`` 规范成小写主机名。

    返回 ``None`` 表示无法识别（调用方按 fail-closed 处理）。
    """
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    if "://" in s:
        s = s.split("://", 1)[1]
    s = s.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if "@" in s:  # 去掉 userinfo
        s = s.rsplit("@", 1)[1]
    if s.startswith("["):  # [::1]:443
        end = s.find("]")
        if end < 0:
            return None
        s = s[1:end]
    elif s.count(":") == 1:  # host:port（IPv6 裸字面量不带端口，避免误切）
        host, _, port = s.partition(":")
        if port.isdigit() or port == "":
            s = host
    s = s.rstrip(".").lower()
    if not s or not _HOST_CHARS.match(s):
        return None
    return s


def is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def host_allowed(host: str, patterns: Iterable[str]) -> bool:
    """精确匹配，或 ``*.suffix`` 匹配子域（**不匹配 apex**）。"""
    h = host.lower().rstrip(".")
    for raw in patterns:
        p = str(raw).strip().lower().rstrip(".")
        if not p:
            continue
        if p.startswith("*."):
            suffix = p[2:]
            if h.endswith("." + suffix) and len(h) > len(suffix) + 1:
                return True
        elif h == p:
            return True
    return False


def _is_metadata_ip(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return str(addr) in METADATA_IPS


def ip_block_reason(
    addr: ipaddress.IPv4Address | ipaddress.IPv6Address,
    *,
    allow_private_for_test: bool,
) -> str | None:
    """返回阻断原因；``None`` 表示允许。"""
    if _is_metadata_ip(addr):
        return "metadata_address"
    if not addr.is_global and not allow_private_for_test:
        return "private_address"
    return None


# ---------------------------------------------------------------------------
# 配置与审计
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Allowlist:
    domains: tuple[str, ...] = ()
    ports: tuple[int, ...] = DEFAULT_PORTS

    @classmethod
    def from_mapping(cls, doc: Mapping[str, Any]) -> "Allowlist":
        domains_raw = doc.get("domains")
        ports_raw = doc.get("ports")
        if domains_raw is None:
            domains_raw = []
        if ports_raw is None:
            ports_raw = DEFAULT_PORTS
        if not isinstance(domains_raw, (list, tuple)):
            raise ValueError("allowlist.domains must be a list")
        if not isinstance(ports_raw, (list, tuple)):
            raise ValueError("allowlist.ports must be a list")
        domains = tuple(str(d).strip() for d in domains_raw if str(d).strip())
        ports: list[int] = []
        for p in ports_raw:
            n = int(p)
            if not (1 <= n <= 65535):
                raise ValueError(f"invalid port: {p}")
            ports.append(n)
        if not ports:
            raise ValueError("allowlist.ports must not be empty")
        return cls(domains=domains, ports=tuple(sorted(set(ports))))

    @classmethod
    def from_path(cls, path: str | Path) -> "Allowlist":
        raw = Path(path).read_text(encoding="utf-8")
        doc = yaml.safe_load(raw)
        if not isinstance(doc, Mapping):
            raise ValueError("allowlist file must contain a mapping")
        # 兼容 domains 直接写在顶层（无 version 包装）与 {allowlist: {...}} 两种写法
        if "allowlist" in doc and isinstance(doc["allowlist"], Mapping):
            doc = doc["allowlist"]
        return cls.from_mapping(doc)


class AuditLog:
    """逐连接一行 NDJSON；线程安全；``path`` 为 ``None`` 时不落盘。"""

    def __init__(self, path: str | Path | None) -> None:
        self.path = None if path is None else str(path)
        self._lock = threading.Lock()

    def write(self, record: Mapping[str, Any]) -> None:
        if self.path is None:
            return
        line = json.dumps(dict(record), ensure_ascii=False, sort_keys=True)
        with self._lock:
            if self.path == "-":
                sys.stdout.write(line + "\n")
                sys.stdout.flush()
                return
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")


# ---------------------------------------------------------------------------
# 代理
# ---------------------------------------------------------------------------


@dataclass
class Decision:
    allow: bool
    reason: str
    host: str | None = None
    port: int | None = None
    resolved_ips: tuple[str, ...] = ()


class StartupRefused(RuntimeError):
    """启动期拒绝（CLI 应捕获并 exit 2）。"""


def resolve_mode(env: Mapping[str, str] | None = None) -> str:
    """返回 ``prod`` 或 ``dev``，**fail-closed**。

    * 未设置 → ``dev``（本机开发/测试）
    * ``dev`` / ``development`` / ``test`` / ``staging`` → ``dev``
    * 其他任何值（含 ``prod`` / ``production`` / 拼写错误）→ ``prod``
    """
    raw = (env if env is not None else os.environ).get("GOV_ENV", "")
    value = str(raw).strip().lower()
    if value in ("", "dev", "development", "test", "staging"):
        return "dev"
    return "prod"


def validate_startup(
    args: argparse.Namespace, env: Mapping[str, str] | None = None
) -> tuple[str, bool]:
    """校验危险开关；返回 ``(mode, allow_private_for_test)``，违规抛 ``StartupRefused``。"""
    mode = resolve_mode(env)
    allow_private = bool(getattr(args, "allow_private_for_test", False))
    confirm = bool(getattr(args, "allow_list_allow_private", False))
    if allow_private and mode == "prod":
        raise StartupRefused(
            "--allow-private-for-test is forbidden when GOV_ENV=prod "
            "(unset GOV_ENV or set GOV_ENV=dev only on an isolated test box)"
        )
    if allow_private and not confirm:
        raise StartupRefused(
            "--allow-private-for-test requires the explicit second switch "
            "--allow-list-allow-private (both are required; this is deliberate)"
        )
    return mode, allow_private


class EgressProxy:
    """回环监听的最小 egress 代理。

    只做"域名 allowlist + IP 校验 + 端口白名单"，不做 TLS 终结、不做认证。
    """

    def __init__(
        self,
        allowlist: Allowlist,
        audit: AuditLog | None = None,
        *,
        bind_host: str = "127.0.0.1",
        bind_port: int = 0,
        max_conns: int = 32,
        connect_timeout: float = 5.0,
        idle_timeout: float = 30.0,
        allow_private_for_test: bool = False,
        allow_private_confirm: bool = False,
        clock: Any = time.time,
    ) -> None:
        if allow_private_for_test and not allow_private_confirm:
            raise ValueError(
                "allow_private_for_test requires explicit allow_private_confirm=True"
            )
        if allow_private_for_test and resolve_mode() == "prod":
            raise ValueError("allow_private_for_test is forbidden when GOV_ENV=prod")
        self.allowlist = allowlist
        self.audit = audit or AuditLog(None)
        self.bind_host = bind_host
        self.bind_port = bind_port
        self.max_conns = max(1, int(max_conns))
        self.connect_timeout = float(connect_timeout)
        self.idle_timeout = float(idle_timeout)
        self.allow_private_for_test = bool(allow_private_for_test)
        self.clock = clock
        self._slots = threading.BoundedSemaphore(self.max_conns)
        self._stop = threading.Event()
        self._listener: socket.socket | None = None
        self._thread: threading.Thread | None = None

    # -- 生命周期 ---------------------------------------------------------

    @property
    def port(self) -> int:
        if self._listener is None:
            raise RuntimeError("proxy not started")
        return int(self._listener.getsockname()[1])

    def start(self) -> "EgressProxy":
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((self.bind_host, self.bind_port))
        listener.listen(64)
        listener.settimeout(0.2)
        self._listener = listener
        self._thread = threading.Thread(target=self._accept_loop, name="egress-proxy", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._listener is not None:
            try:
                self._listener.close()
            except OSError:
                pass
            self._listener = None
        if self._thread is not None:
            self._thread.join(timeout=3.0)

    def __enter__(self) -> "EgressProxy":
        return self.start()

    def __exit__(self, *exc: Any) -> None:
        self.stop()

    # -- 判定 -------------------------------------------------------------

    def authorize(self, host_raw: str | None, port: int) -> Decision:
        host = normalize_host(host_raw)
        if host is None:
            return Decision(False, "invalid_target")
        if not host_allowed(host, self.allowlist.domains):
            return Decision(False, "not_allowlisted", host, port)
        if port not in self.allowlist.ports:
            return Decision(False, "port_not_allowed", host, port)
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            return Decision(False, f"dns_error:{type(exc).__name__}", host, port)
        ips: list[str] = []
        for info in infos:
            ip = str(info[4][0])
            if ip not in ips:
                ips.append(ip)
        for ip in ips:
            addr = ipaddress.ip_address(ip)
            reason = ip_block_reason(addr, allow_private_for_test=self.allow_private_for_test)
            if reason is not None:
                return Decision(False, reason, host, port, tuple(ips))
        return Decision(True, "allow", host, port, tuple(ips))

    # -- 接入 -------------------------------------------------------------

    def _accept_loop(self) -> None:
        assert self._listener is not None
        while not self._stop.is_set():
            try:
                conn, addr = self._listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            if not self._slots.acquire(blocking=False):
                self._audit(
                    client=f"{addr[0]}:{addr[1]}",
                    method="-",
                    host=None,
                    port=None,
                    decision="deny",
                    reason="too_many_connections",
                    resolved_ips=[],
                )
                self._send_status(conn, 503, "too_many_connections")
                self._close_gracefully(conn)
                continue
            t = threading.Thread(target=self._serve, args=(conn, addr), daemon=True)
            t.start()

    def _serve(self, conn: socket.socket, addr: tuple[str, int]) -> None:
        try:
            self._handle(conn, addr)
        except Exception:  # noqa: BLE001 - 代理不能因为单连接异常就崩
            if os.environ.get("EGRESS_PROXY_DEBUG") == "1":  # pragma: no cover
                import traceback

                traceback.print_exc()
        finally:
            try:
                conn.close()
            except OSError:
                pass
            self._slots.release()

    def _handle(self, conn: socket.socket, addr: tuple[str, int]) -> None:
        client = f"{addr[0]}:{addr[1]}"
        conn.settimeout(self.idle_timeout)
        head, leftover = self._read_head(conn)
        if head is None:
            self._audit(client=client, method="-", host=None, port=None, decision="deny", reason="bad_request", resolved_ips=[])
            self._send_status(conn, 400, "bad_request")
            return
        head_text = head.decode("latin-1", "replace")
        line = head_text.split("\r\n", 1)[0]
        parts = line.split(" ")
        if len(parts) < 2:
            self._audit(client=client, method="-", host=None, port=None, decision="deny", reason="bad_request", resolved_ips=[])
            self._send_status(conn, 400, "bad_request")
            return
        method, target = parts[0].upper(), parts[1]

        if method == "CONNECT":
            host_raw, port = _split_authority(target, default_port=443)
        else:
            parsed = urllib.parse.urlsplit(target)
            if parsed.scheme not in ("http", ""):
                decision = Decision(False, "unsupported_scheme", None, None)
                self._audit(client=client, method=method, host=None, port=None, decision="deny", reason=decision.reason, resolved_ips=[])
                self._send_status(conn, 403, decision.reason)
                return
            if not parsed.hostname:
                decision = Decision(False, "invalid_target", None, None)
                self._audit(client=client, method=method, host=None, port=None, decision="deny", reason=decision.reason, resolved_ips=[])
                self._send_status(conn, 403, decision.reason)
                return
            host_raw = parsed.hostname
            port = parsed.port or 80

        decision = self.authorize(host_raw, port)
        self._audit(
            client=client,
            method=method,
            host=decision.host or normalize_host(host_raw),
            port=port,
            decision="allow" if decision.allow else "deny",
            reason=decision.reason,
            resolved_ips=list(decision.resolved_ips),
        )
        if not decision.allow:
            self._send_status(conn, 403, decision.reason)
            return

        try:
            upstream = socket.create_connection(
                (decision.resolved_ips[0], port), timeout=self.connect_timeout
            )
        except OSError as exc:
            self._audit(
                client=client,
                method=method,
                host=decision.host,
                port=port,
                decision="deny",
                reason=f"connect_error:{type(exc).__name__}",
                resolved_ips=list(decision.resolved_ips),
            )
            self._send_status(conn, 502, "connect_error")
            return

        try:
            if method == "CONNECT":
                conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                self._relay(conn, upstream)
            else:
                self._forward_http(conn, upstream, method, target, head_text, leftover)
        finally:
            try:
                upstream.close()
            except OSError:
                pass

    # -- HTTP 转发 --------------------------------------------------------

    def _forward_http(
        self,
        client: socket.socket,
        upstream: socket.socket,
        method: str,
        target: str,
        head_text: str,
        leftover: bytes,
    ) -> None:
        parsed = urllib.parse.urlsplit(target)
        path = urllib.parse.urlunsplit(("", "", parsed.path or "/", parsed.query, ""))
        lines = head_text.split("\r\n")
        out: list[str] = [f"{method} {path} HTTP/1.1"]
        have_host = False
        for raw in lines[1:]:
            if not raw:
                continue
            name, _, value = raw.partition(":")
            low = name.strip().lower()
            if low in {"proxy-connection", "connection"}:
                continue
            if low == "host":
                have_host = True
            out.append(f"{name.strip()}: {value.strip()}")
        if not have_host:
            host = parsed.hostname or ""
            port = parsed.port or 80
            host_header = f"{host}:{port}" if port != 80 else host
            out.append(f"Host: {host_header}")
        out.append("Connection: close")
        request = ("\r\n".join(out) + "\r\n\r\n").encode("latin-1", "replace")

        # 请求体：按 Content-Length 补齐（v0 不支持 chunked 请求体）
        content_length = 0
        for raw in lines[1:]:
            name, _, value = raw.partition(":")
            if name.strip().lower() == "content-length" and value.strip().isdigit():
                content_length = int(value.strip())
        body = leftover[:content_length]
        remaining = content_length - len(body)
        while remaining > 0:
            chunk = client.recv(min(CHUNK, remaining))
            if not chunk:
                break
            body += chunk
            remaining -= len(chunk)

        upstream.settimeout(self.idle_timeout)
        upstream.sendall(request)
        if body:
            upstream.sendall(body)
        self._relay(client, upstream, client_to_upstream=False)

    # -- 工具 -------------------------------------------------------------

    def _read_head(self, conn: socket.socket) -> tuple[bytes | None, bytes]:
        buf = b""
        while b"\r\n\r\n" not in buf:
            if len(buf) > MAX_HEADER_BYTES:
                return None, b""
            try:
                chunk = conn.recv(CHUNK)
            except (socket.timeout, OSError):
                return None, b""
            if not chunk:
                return None, b""
            buf += chunk
        head, _, rest = buf.partition(b"\r\n\r\n")
        return head, rest

    def _relay(
        self,
        client: socket.socket,
        upstream: socket.socket,
        *,
        client_to_upstream: bool = True,
    ) -> None:
        sockets = [client, upstream]
        for s in sockets:
            s.setblocking(False)
        try:
            while not self._stop.is_set():
                readable, _, _ = select.select(sockets, [], [], self.idle_timeout)
                if not readable:
                    return
                for src in readable:
                    dst = upstream if src is client else client
                    if src is client and not client_to_upstream:
                        # 响应阶段：客户端侧数据忽略（HTTP/1.1 + Connection: close 语义）
                        try:
                            data = src.recv(CHUNK)
                        except OSError:
                            return
                        if not data:
                            return
                        continue
                    try:
                        data = src.recv(CHUNK)
                    except (BlockingIOError, InterruptedError):
                        continue
                    except OSError:
                        return
                    if not data:
                        return
                    try:
                        dst.sendall(data)
                    except OSError:
                        return
        finally:
            for s in sockets:
                try:
                    s.setblocking(True)
                except OSError:
                    pass

    def _send_status(self, conn: socket.socket, status: int, reason: str) -> None:
        text = {
            400: "Bad Request",
            403: "Forbidden",
            502: "Bad Gateway",
            503: "Service Unavailable",
        }.get(status, "Error")
        body = reason.encode("latin-1", "replace")
        try:
            conn.sendall(
                f"HTTP/1.1 {status} {text}\r\n"
                f"Content-Type: text/plain; charset=utf-8\r\n"
                f"Content-Length: {len(body)}\r\n"
                f"Connection: close\r\n\r\n".encode("latin-1")
                + body
            )
        except OSError:
            pass
        self._close_gracefully(conn)

    @staticmethod
    def _close_gracefully(conn: socket.socket, grace: float = 0.2) -> None:
        """先 shutdown 写入、再短时间排空读缓冲，避免带未读数据 close 触发 RST。

        Windows 上尤其明显：客户端刚发出请求就被 close，会丢掉我们刚写回的
        403/503 响应（客户端收到 ECONNRESET）。
        """
        try:
            conn.shutdown(socket.SHUT_WR)
        except OSError:
            pass
        try:
            conn.settimeout(grace)
            deadline = time.monotonic() + grace
            while time.monotonic() < deadline:
                if not conn.recv(4096):
                    break
        except (socket.timeout, OSError):
            pass
        try:
            conn.close()
        except OSError:
            pass

    def _audit(
        self,
        *,
        client: str,
        method: str,
        host: str | None,
        port: int | None,
        decision: str,
        reason: str,
        resolved_ips: Sequence[str],
    ) -> None:
        self.audit.write(
            {
                "ts": round(float(self.clock()), 3),
                "client": client,
                "method": method,
                "host": host,
                "port": port,
                "decision": decision,
                "reason": reason,
                "resolved_ips": list(resolved_ips),
            }
        )


def _split_authority(target: str, *, default_port: int) -> tuple[str, int]:
    authority = target.strip()
    if authority.startswith("["):
        end = authority.find("]")
        if end > 0:
            host = authority[1:end]
            rest = authority[end + 1 :]
            if rest.startswith(":") and rest[1:].isdigit():
                return host, int(rest[1:])
            return host, default_port
    if authority.count(":") == 1:
        host, _, port = authority.partition(":")
        if port.isdigit():
            return host, int(port)
    return authority, default_port


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Egress proxy v0（allowlist + 私网/元数据阻断）")
    ap.add_argument("--bind", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8888)
    ap.add_argument("--allowlist", required=True, help="allowlist YAML 路径")
    ap.add_argument("--audit", default="-", help="审计 NDJSON 路径，'-' 表示 stdout")
    ap.add_argument("--max-conns", type=int, default=32)
    ap.add_argument("--connect-timeout", type=float, default=5.0)
    ap.add_argument("--idle-timeout", type=float, default=30.0)
    ap.add_argument("--allow-private-for-test", action="store_true", help="仅测试：允许私网/回环地址（需双开关）")
    ap.add_argument(
        "--allow-list-allow-private",
        action="store_true",
        help="危险开关的显式二次确认（与 --allow-private-for-test 同时给出才生效）",
    )
    ap.add_argument("--print-port", action="store_true", help="绑定后打印 LISTENING <host>:<port>")
    return ap.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        mode, allow_private = validate_startup(args)
    except StartupRefused as exc:
        print(f"[egress-proxy] REFUSING TO START: {exc}", file=sys.stderr)
        return 2
    allowlist = Allowlist.from_path(args.allowlist)
    if allow_private:
        print(
            "[egress-proxy] WARNING: --allow-private-for-test is for local tests only; "
            "never use it in production",
            file=sys.stderr,
        )
    proxy = EgressProxy(
        allowlist,
        AuditLog(args.audit),
        bind_host=args.bind,
        bind_port=args.port,
        max_conns=args.max_conns,
        connect_timeout=args.connect_timeout,
        idle_timeout=args.idle_timeout,
        allow_private_for_test=allow_private,
        allow_private_confirm=args.allow_list_allow_private,
    )
    proxy.start()
    print(
        f"[egress-proxy] mode={mode} allow_private_for_test={allow_private} "
        f"listen={args.bind}:{proxy.port} max_conns={proxy.max_conns}",
        flush=True,
    )
    if args.print_port:
        print(f"LISTENING {args.bind}:{proxy.port}", flush=True)
    try:
        while True:
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    finally:
        proxy.stop()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
