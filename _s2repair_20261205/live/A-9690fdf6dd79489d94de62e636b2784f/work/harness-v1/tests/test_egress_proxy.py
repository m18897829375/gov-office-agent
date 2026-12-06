"""T39：egress proxy v0（allowlist + 私网/元数据阻断）的测试。

所有网络交互都只连本机 stub（``127.0.0.1``），不访问外网。
"""

from __future__ import annotations

import http.server
import json
import os
import socket
import subprocess
import sys
import socketserver
import threading
import time
from pathlib import Path

import pytest
import yaml

from sandbox import egress_proxy as ep

SANDBOX = Path(__file__).resolve().parents[1] / "sandbox"


# ---------------------------------------------------------------------------
# 单元：主机名 / allowlist / IP 判定
# ---------------------------------------------------------------------------


def test_normalize_host_variants() -> None:
    assert ep.normalize_host("HTTP://User:pw@Example.COM:8443/a?b=1") == "example.com"
    assert ep.normalize_host("[::1]:443") == "::1"
    assert ep.normalize_host("127.0.0.1:8080") == "127.0.0.1"
    assert ep.normalize_host("example.com.") == "example.com"
    assert ep.normalize_host(None) is None
    assert ep.normalize_host("   ") is None
    assert ep.normalize_host("bad host!") is None


def test_host_allowed_exact_and_wildcard() -> None:
    patterns = ["example.gov.cn", "*.gov.cn"]
    assert ep.host_allowed("example.gov.cn", patterns)
    assert ep.host_allowed("api.gov.cn", patterns)
    assert ep.host_allowed("a.b.gov.cn", patterns)
    assert not ep.host_allowed("gov.cn", patterns), "wildcard 不应匹配 apex"
    assert not ep.host_allowed("evilgov.cn", patterns), "后缀必须带点边界"
    assert not ep.host_allowed("gov.cn.evil.com", patterns)


def test_host_allowed_empty_patterns() -> None:
    assert not ep.host_allowed("example.com", [])


def test_ip_block_reason_metadata_always() -> None:
    import ipaddress

    for raw in ("169.254.169.254", "169.254.170.2", "100.100.100.200"):
        assert ep.ip_block_reason(ipaddress.ip_address(raw), allow_private_for_test=True) == "metadata_address"
        assert ep.ip_block_reason(ipaddress.ip_address(raw), allow_private_for_test=False) == "metadata_address"


def test_ip_block_reason_private_vs_public() -> None:
    import ipaddress

    assert ep.ip_block_reason(ipaddress.ip_address("127.0.0.1"), allow_private_for_test=False) == "private_address"
    assert ep.ip_block_reason(ipaddress.ip_address("10.1.2.3"), allow_private_for_test=False) == "private_address"
    assert ep.ip_block_reason(ipaddress.ip_address("::1"), allow_private_for_test=False) == "private_address"
    assert ep.ip_block_reason(ipaddress.ip_address("127.0.0.1"), allow_private_for_test=True) is None
    assert ep.ip_block_reason(ipaddress.ip_address("93.184.216.34"), allow_private_for_test=False) is None


def test_allowlist_from_path_example() -> None:
    al = ep.Allowlist.from_path(SANDBOX / "egress_allowlist.example.yaml")
    assert "lab.local" in al.domains
    assert "*.example.gov.cn" in al.domains
    assert 443 in al.ports and 80 in al.ports


def test_allowlist_rejects_invalid() -> None:
    with pytest.raises(ValueError):
        ep.Allowlist.from_mapping({"domains": "not-a-list", "ports": [443]})
    with pytest.raises(ValueError):
        ep.Allowlist.from_mapping({"domains": [], "ports": []})
    with pytest.raises(ValueError):
        ep.Allowlist.from_mapping({"domains": [], "ports": [70000]})


# ---------------------------------------------------------------------------
# 判定（authorize）——不建连接
# ---------------------------------------------------------------------------


def test_authorize_not_allowlisted() -> None:
    proxy = ep.EgressProxy(ep.Allowlist(domains=("example.com",), ports=(80,)))
    d = proxy.authorize("127.0.0.1", 80)
    assert not d.allow and d.reason == "not_allowlisted"


def test_authorize_port_not_allowed() -> None:
    proxy = ep.EgressProxy(
        ep.Allowlist(domains=("127.0.0.1",), ports=(443,)), allow_private_for_test=True, allow_private_confirm=True
    )
    d = proxy.authorize("127.0.0.1", 8080)
    assert not d.allow and d.reason == "port_not_allowed"


def test_authorize_private_denied_without_test_flag() -> None:
    proxy = ep.EgressProxy(ep.Allowlist(domains=("127.0.0.1",), ports=(80,)))
    d = proxy.authorize("127.0.0.1", 80)
    assert not d.allow and d.reason == "private_address"
    assert d.resolved_ips and d.resolved_ips[0] == "127.0.0.1"


def test_authorize_private_allowed_with_test_flag() -> None:
    proxy = ep.EgressProxy(
        ep.Allowlist(domains=("127.0.0.1",), ports=(80,)), allow_private_for_test=True, allow_private_confirm=True
    )
    d = proxy.authorize("127.0.0.1", 80)
    assert d.allow and d.reason == "allow"


def test_authorize_metadata_denied_even_with_test_flag() -> None:
    proxy = ep.EgressProxy(
        ep.Allowlist(domains=("169.254.169.254",), ports=(80,)), allow_private_for_test=True, allow_private_confirm=True
    )
    d = proxy.authorize("169.254.169.254", 80)
    assert not d.allow and d.reason == "metadata_address"


def test_authorize_empty_allowlist_denies_all() -> None:
    proxy = ep.EgressProxy(ep.Allowlist(domains=(), ports=(80,)), allow_private_for_test=True, allow_private_confirm=True)
    d = proxy.authorize("127.0.0.1", 80)
    assert not d.allow and d.reason == "not_allowlisted"


# ---------------------------------------------------------------------------
# stub 服务
# ---------------------------------------------------------------------------


class _StubHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def do_GET(self) -> None:  # noqa: N802
        body = b"hello-from-stub"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        out = b"post:" + body
        self.send_response(200)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *args: object) -> None:  # 静音
        return


class _ThreadingServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


@pytest.fixture()
def http_stub():
    server = _ThreadingServer(("127.0.0.1", 0), _StubHandler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield server, int(server.server_address[1])
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


class _EchoServer(threading.Thread):
    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.port = int(self.sock.getsockname()[1])
        self._stop_event = threading.Event()

    def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._echo, args=(conn,), daemon=True).start()

    def _echo(self, conn: socket.socket) -> None:
        with conn:
            while True:
                try:
                    data = conn.recv(4096)
                except OSError:
                    return
                if not data:
                    return
                conn.sendall(data)

    def stop(self) -> None:
        self._stop_event.set()
        try:
            self.sock.close()
        except OSError:
            pass


@pytest.fixture()
def echo_stub():
    server = _EchoServer()
    server.start()
    try:
        yield server
    finally:
        server.stop()
        server.join(timeout=3)


@pytest.fixture()
def make_proxy(tmp_path: Path):
    started: list[ep.EgressProxy] = []

    def _make(domains, ports, *, allow_private=True, max_conns=8, idle_timeout=5.0):
        audit = ep.AuditLog(tmp_path / "audit.ndjson")
        proxy = ep.EgressProxy(
            ep.Allowlist(domains=tuple(domains), ports=tuple(ports)),
            audit,
            allow_private_for_test=allow_private,
            allow_private_confirm=True,
            max_conns=max_conns,
            idle_timeout=idle_timeout,
            connect_timeout=3.0,
        ).start()
        started.append(proxy)
        return proxy, tmp_path / "audit.ndjson"

    try:
        yield _make
    finally:
        for p in started:
            p.stop()


def _read_until_close(sock: socket.socket, timeout: float = 5.0) -> bytes:
    sock.settimeout(timeout)
    chunks: list[bytes] = []
    while True:
        try:
            data = sock.recv(65536)
        except socket.timeout:
            break
        except OSError:
            break
        if not data:
            break
        chunks.append(data)
    return b"".join(chunks)


def _audit_lines(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


# ---------------------------------------------------------------------------
# 端到端
# ---------------------------------------------------------------------------


def test_http_forward_allowed(make_proxy, http_stub) -> None:
    _, stub_port = http_stub
    proxy, audit = make_proxy(["127.0.0.1"], [stub_port])
    with socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as s:
        s.sendall(
            f"GET http://127.0.0.1:{stub_port}/ok HTTP/1.1\r\nHost: 127.0.0.1:{stub_port}\r\n\r\n".encode()
        )
        raw = _read_until_close(s)
    assert b"200" in raw.split(b"\r\n", 1)[0]
    assert b"hello-from-stub" in raw
    records = _audit_lines(audit)
    assert records and records[-1]["decision"] == "allow"
    assert records[-1]["reason"] == "allow"
    assert records[-1]["host"] == "127.0.0.1"
    assert records[-1]["port"] == stub_port
    assert records[-1]["resolved_ips"] == ["127.0.0.1"]


def test_http_post_body_forwarded(make_proxy, http_stub) -> None:
    _, stub_port = http_stub
    proxy, _ = make_proxy(["127.0.0.1"], [stub_port])
    payload = b"hello-body"
    with socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as s:
        s.sendall(
            (
                f"POST http://127.0.0.1:{stub_port}/echo HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{stub_port}\r\n"
                f"Content-Length: {len(payload)}\r\n\r\n"
            ).encode()
            + payload
        )
        raw = _read_until_close(s)
    assert b"post:hello-body" in raw


def test_http_forward_denied_not_allowlisted(make_proxy, http_stub) -> None:
    _, stub_port = http_stub
    proxy, audit = make_proxy(["allowed.example"], [stub_port])
    with socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as s:
        s.sendall(f"GET http://127.0.0.1:{stub_port}/ HTTP/1.1\r\nHost: x\r\n\r\n".encode())
        raw = _read_until_close(s)
    assert b"403" in raw.split(b"\r\n", 1)[0]
    records = _audit_lines(audit)
    assert records[-1]["decision"] == "deny"
    assert records[-1]["reason"] == "not_allowlisted"


def test_http_forward_denied_private(make_proxy, http_stub) -> None:
    _, stub_port = http_stub
    proxy, audit = make_proxy(["127.0.0.1"], [stub_port], allow_private=False)
    with socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as s:
        s.sendall(f"GET http://127.0.0.1:{stub_port}/ HTTP/1.1\r\nHost: x\r\n\r\n".encode())
        raw = _read_until_close(s)
    assert b"403" in raw.split(b"\r\n", 1)[0]
    assert _audit_lines(audit)[-1]["reason"] == "private_address"


def test_connect_tunnel_allowed(make_proxy, echo_stub) -> None:
    proxy, audit = make_proxy(["127.0.0.1"], [echo_stub.port])
    with socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as s:
        s.sendall(
            f"CONNECT 127.0.0.1:{echo_stub.port} HTTP/1.1\r\nHost: 127.0.0.1:{echo_stub.port}\r\n\r\n".encode()
        )
        s.settimeout(5)
        head = s.recv(4096)
        assert b"200" in head.split(b"\r\n", 1)[0]
        s.sendall(b"ping-through-tunnel")
        echoed = s.recv(4096)
    assert echoed == b"ping-through-tunnel"
    record = _audit_lines(audit)[-1]
    assert record["method"] == "CONNECT" and record["decision"] == "allow"


def test_connect_denied_private(make_proxy, echo_stub) -> None:
    proxy, audit = make_proxy(["127.0.0.1"], [echo_stub.port], allow_private=False)
    with socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as s:
        s.sendall(
            f"CONNECT 127.0.0.1:{echo_stub.port} HTTP/1.1\r\nHost: x\r\n\r\n".encode()
        )
        raw = _read_until_close(s)
    assert b"403" in raw.split(b"\r\n", 1)[0]
    assert _audit_lines(audit)[-1]["reason"] == "private_address"


def test_max_connections_exceeded(make_proxy, http_stub) -> None:
    _, stub_port = http_stub
    proxy, audit = make_proxy(["127.0.0.1"], [stub_port], max_conns=1, idle_timeout=3.0)
    first = socket.create_connection(("127.0.0.1", proxy.port), timeout=5)
    try:
        time.sleep(0.3)  # 让 accept 线程占用唯一槽位
        with socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as second:
            second.sendall(f"GET http://127.0.0.1:{stub_port}/ HTTP/1.1\r\nHost: x\r\n\r\n".encode())
            raw = _read_until_close(second)
        assert b"503" in raw.split(b"\r\n", 1)[0]
        reasons = [r["reason"] for r in _audit_lines(audit)]
        assert "too_many_connections" in reasons
    finally:
        first.close()


def test_audit_one_line_per_connection(make_proxy, http_stub) -> None:
    _, stub_port = http_stub
    proxy, audit = make_proxy(["127.0.0.1"], [stub_port])
    for _ in range(2):
        with socket.create_connection(("127.0.0.1", proxy.port), timeout=5) as s:
            s.sendall(f"GET http://127.0.0.1:{stub_port}/ HTTP/1.1\r\nHost: x\r\n\r\n".encode())
            _read_until_close(s)
    records = _audit_lines(audit)
    assert len(records) == 2
    required = {"ts", "client", "method", "host", "port", "decision", "reason", "resolved_ips"}
    assert required <= set(records[0])


def test_cli_parse_args() -> None:
    args = ep.parse_args(
        [
            "--port",
            "0",
            "--allowlist",
            str(SANDBOX / "egress_allowlist.example.yaml"),
            "--max-conns",
            "4",
            "--allow-private-for-test",
            "--print-port",
        ]
    )
    assert args.port == 0
    assert args.max_conns == 4
    assert args.allow_private_for_test is True
    assert args.print_port is True


def test_proxy_start_stop_binds_ephemeral_port() -> None:
    proxy = ep.EgressProxy(ep.Allowlist(domains=("example.com",), ports=(80,)))
    proxy.start()
    try:
        assert proxy.port > 0
    finally:
        proxy.stop()
    with pytest.raises(RuntimeError):
        _ = proxy.port


# ---------------------------------------------------------------------------
# 危险开关的硬约束（T39 补做）：GOV_ENV=prod 拒绝 + 双开关
# ---------------------------------------------------------------------------


def _args(*extra: str):
    return ep.parse_args(
        ["--allowlist", str(SANDBOX / "egress_allowlist.example.yaml"), *extra]
    )


def test_resolve_mode_fail_closed() -> None:
    assert ep.resolve_mode({}) == "dev"
    assert ep.resolve_mode({"GOV_ENV": "dev"}) == "dev"
    assert ep.resolve_mode({"GOV_ENV": "test"}) == "dev"
    assert ep.resolve_mode({"GOV_ENV": "prod"}) == "prod"
    assert ep.resolve_mode({"GOV_ENV": "production"}) == "prod"
    assert ep.resolve_mode({"GOV_ENV": "staging"}) == "dev"
    assert ep.resolve_mode({"GOV_ENV": "typo-prod"}) == "prod", "未知值必须 fail-closed 成 prod"


def test_validate_prod_refuses_private_switch() -> None:
    args = _args("--allow-private-for-test", "--allow-list-allow-private")
    with pytest.raises(ep.StartupRefused, match="GOV_ENV=prod"):
        ep.validate_startup(args, env={"GOV_ENV": "prod"})


def test_validate_requires_double_switch() -> None:
    args = _args("--allow-private-for-test")
    with pytest.raises(ep.StartupRefused, match="allow-list-allow-private"):
        ep.validate_startup(args, env={"GOV_ENV": "dev"})


def test_validate_prod_without_switch_ok() -> None:
    mode, allow_private = ep.validate_startup(_args(), env={"GOV_ENV": "prod"})
    assert mode == "prod" and allow_private is False


def test_validate_dev_with_double_switch_ok() -> None:
    args = _args("--allow-private-for-test", "--allow-list-allow-private")
    mode, allow_private = ep.validate_startup(args, env={"GOV_ENV": "dev"})
    assert mode == "dev" and allow_private is True


def test_constructor_refuses_private_without_confirm() -> None:
    with pytest.raises(ValueError, match="allow_private_confirm"):
        ep.EgressProxy(ep.Allowlist(domains=("127.0.0.1",), ports=(80,)), allow_private_for_test=True)


def test_constructor_refuses_private_in_prod(monkeypatch) -> None:
    monkeypatch.setenv("GOV_ENV", "prod")
    with pytest.raises(ValueError, match="GOV_ENV=prod"):
        ep.EgressProxy(
            ep.Allowlist(domains=("127.0.0.1",), ports=(80,)),
            allow_private_for_test=True,
            allow_private_confirm=True,
        )


def test_constructor_prod_without_switch_still_denies_private(monkeypatch) -> None:
    monkeypatch.setenv("GOV_ENV", "prod")
    proxy = ep.EgressProxy(ep.Allowlist(domains=("127.0.0.1",), ports=(80,)))
    decision = proxy.authorize("127.0.0.1", 80)
    assert not decision.allow and decision.reason == "private_address"


def test_cli_prod_private_exits_2() -> None:
    env = {**os.environ, "GOV_ENV": "prod"}
    proc = subprocess.run(
        [
            sys.executable,
            str(SANDBOX / "egress_proxy.py"),
            "--port",
            "0",
            "--allowlist",
            str(SANDBOX / "egress_allowlist.example.yaml"),
            "--allow-private-for-test",
            "--allow-list-allow-private",
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 2
    assert "REFUSING TO START" in proc.stderr and "GOV_ENV=prod" in proc.stderr


def test_cli_single_switch_exits_2() -> None:
    proc = subprocess.run(
        [
            sys.executable,
            str(SANDBOX / "egress_proxy.py"),
            "--port",
            "0",
            "--allowlist",
            str(SANDBOX / "egress_allowlist.example.yaml"),
            "--allow-private-for-test",
        ],
        env={**os.environ, "GOV_ENV": "dev"},
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 2
    assert "allow-list-allow-private" in proc.stderr


def test_cli_banner_reports_mode_and_flag(tmp_path: Path) -> None:
    proc = subprocess.Popen(
        [
            sys.executable,
            str(SANDBOX / "egress_proxy.py"),
            "--port",
            "0",
            "--allowlist",
            str(SANDBOX / "egress_allowlist.example.yaml"),
            "--audit",
            str(tmp_path / "audit.ndjson"),
        ],
        env={**os.environ, "GOV_ENV": "dev"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        line = proc.stdout.readline()
        assert "mode=dev" in line and "allow_private_for_test=False" in line
    finally:
        proc.terminate()
        proc.wait(timeout=5)
