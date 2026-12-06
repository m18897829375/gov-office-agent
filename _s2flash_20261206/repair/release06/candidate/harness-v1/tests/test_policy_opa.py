# -*- coding: utf-8 -*-
"""`OPAEngine` 适配器测试：全部失败模式必须 fail-closed，且默认引擎不被改变。"""

from __future__ import annotations

import hashlib
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from gov_harness.cli import OPA_REGO_PATH, build_policy, build_runtime, make_ctx
from gov_harness.models import (
    Clearance,
    Decision,
    NetworkDecl,
    Protocol_,
    SideEffect,
    Subject,
    ToolSpec,
    Verdict,
)
from gov_harness.policy import PolicyError, YamlPolicyEngine
from gov_harness.policy_opa import FAIL_CLOSED_RULE, OPAEngine

from conftest import approve


# ---------------------------------------------------------------- mock OPA


class _State:
    def __init__(self) -> None:
        self.mode = "ok"
        self.delay = 0.0
        self.last_input: Any = None


def _handler(state: _State) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - http.server 接口
            length = int(self.headers.get("Content-Length", "0") or 0)
            raw_body = self.rfile.read(length)
            try:
                state.last_input = json.loads(raw_body.decode("utf-8")).get("input")
            except Exception:  # noqa: BLE001 - 测试替身
                state.last_input = None
            if state.delay:
                time.sleep(state.delay)
            code, raw = _response(state.mode)
            try:
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                # 客户端超时/断开后写会失败；Windows 上是 ConnectionAbortedError
                # （WinError 10053）。不 catch 会被 socketserver 以
                # "Exception occurred during processing of request" 打到 stderr，
                # 看起来像测试失败，其实只是测试替身的收尾噪声。
                pass

        def log_message(self, *args: Any) -> None:  # pragma: no cover - 静音
            return None

    return Handler


def _response(mode: str) -> tuple[int, bytes]:
    if mode == "ok":
        return 200, json.dumps(
            {"result": {"verdict": "allow", "rule": "allow-read-doc", "reason": "rule:allow-read-doc", "required_role": None}}
        ).encode()
    if mode == "require":
        return 200, json.dumps(
            {
                "result": {
                    "verdict": "require_approval",
                    "rule": "approve-write-record",
                    "reason": "rule:approve-write-record",
                    "required_role": "reviewer",
                }
            }
        ).encode()
    if mode == "http500":
        return 500, b"boom"
    if mode == "badjson":
        return 200, b"{not-json"
    if mode == "empty":
        return 200, b"{}"
    if mode == "not_object":
        return 200, b"[1,2,3]"
    if mode == "invalid_verdict":
        return 200, json.dumps({"result": {"verdict": "maybe", "rule": "x"}}).encode()
    if mode == "missing_rule":
        return 200, json.dumps({"result": {"verdict": "allow"}}).encode()
    raise AssertionError(mode)


@pytest.fixture()
def opa_server():
    state = _State()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(state))
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield url, state
    finally:
        server.shutdown()
        server.server_close()


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    return port


def _engine(url: str) -> OPAEngine:
    return OPAEngine.from_path(OPA_REGO_PATH, url, timeout_ms=200)


def _subject(role: str = "clerk", clearance: Clearance = Clearance.PUBLIC) -> Subject:
    return Subject(user_id="u1", tenant_id="t1", roles=frozenset({role}), clearance=clearance)


def _spec(name: str = "lab.read_doc", side: SideEffect = SideEffect.NONE) -> ToolSpec:
    return ToolSpec(
        name=name,
        version="1.0.0",
        schema={},
        side_effect=side,
        idempotency_key=None if side is SideEffect.NONE else "{task_id}:{step}",
        network=NetworkDecl(declared=True, domains=("lab.local",)),
        max_clearance=Clearance.SECRET,
        timeout_ms=5000,
        result_budget_chars=4096,
        protocol=Protocol_.BUILTIN,
    )


# ---------------------------------------------------------------- 正常路径


def test_decide_maps_verdict_rule_and_fingerprint(opa_server) -> None:
    url, _ = opa_server
    engine = _engine(url)
    decision = engine.decide(_subject(), _spec(), {})
    assert decision.verdict is Verdict.ALLOW
    assert decision.matched_rule == "allow-read-doc"
    assert decision.reason == "rule:allow-read-doc"
    assert decision.policy_fingerprint == engine.fingerprint


def test_required_role_is_passed_through(opa_server) -> None:
    url, state = opa_server
    state.mode = "require"
    decision = _engine(url).decide(_subject("reviewer"), _spec("lab.write_record", SideEffect.WRITE), {})
    assert decision.verdict is Verdict.REQUIRE_APPROVAL
    assert decision.required_role == "reviewer"


def test_only_minimal_input_is_sent(opa_server) -> None:
    url, state = opa_server
    _engine(url).decide(_subject(), _spec(), {"secret": "should-not-leave-gateway"})
    assert state.last_input is not None
    assert set(state.last_input) == {"subject", "tool"}
    assert "should-not-leave-gateway" not in json.dumps(state.last_input)
    assert state.last_input["subject"]["roles"] == ["clerk"]


# ---------------------------------------------------------------- fail-closed


@pytest.mark.parametrize(
    ("mode", "needle"),
    [
        ("http500", "http_500"),
        ("badjson", "bad_json"),
        ("empty", "empty_result"),
        ("not_object", "bad_json"),
        ("invalid_verdict", "invalid_verdict"),
        ("missing_rule", "missing_rule"),
    ],
)
def test_failure_modes_fail_closed(opa_server, mode: str, needle: str) -> None:
    url, state = opa_server
    state.mode = mode
    engine = _engine(url)
    decision = engine.decide(_subject(), _spec(), {})
    assert decision.verdict is Verdict.DENY
    assert decision.matched_rule == FAIL_CLOSED_RULE
    assert decision.reason.startswith("opa_unavailable:")
    assert needle in decision.reason
    assert engine.last_error == decision.reason


def test_timeout_fails_closed(opa_server) -> None:
    url, state = opa_server
    state.delay = 0.5
    engine = OPAEngine.from_path(OPA_REGO_PATH, url, timeout_ms=50)
    decision = engine.decide(_subject(), _spec(), {})
    assert decision.verdict is Verdict.DENY
    assert decision.reason == "opa_unavailable:timeout"
    assert decision.matched_rule == FAIL_CLOSED_RULE


def test_connection_refused_fails_closed() -> None:
    engine = OPAEngine.from_path(OPA_REGO_PATH, f"http://127.0.0.1:{_free_port()}", timeout_ms=200)
    decision = engine.decide(_subject(), _spec(), {})
    assert decision.verdict is Verdict.DENY
    assert decision.reason.startswith("opa_unavailable:")
    assert decision.matched_rule == FAIL_CLOSED_RULE


def test_fail_closed_never_returns_none_fields() -> None:
    engine = OPAEngine.from_path(OPA_REGO_PATH, f"http://127.0.0.1:{_free_port()}")
    decision = engine.decide(_subject(), _spec(), {})
    assert isinstance(decision, Decision)
    assert decision.policy_fingerprint == engine.fingerprint


# ---------------------------------------------------------------- 构造与元数据


def test_fingerprint_is_rego_sha256() -> None:
    engine = OPAEngine.from_path(OPA_REGO_PATH)
    expected = "sha256:" + hashlib.sha256(OPA_REGO_PATH.read_bytes()).hexdigest()
    assert engine.fingerprint == expected


def test_sibling_meta_supplies_egress_and_autonomy() -> None:
    engine = OPAEngine.from_path(OPA_REGO_PATH)
    assert engine.egress_allowlist == frozenset({"lab.local"})
    assert engine.autonomy_default.value == "approve_writes"


def test_missing_meta_defaults_to_fail_closed_egress(tmp_path: Path) -> None:
    rego = tmp_path / "opa.rego"
    rego.write_bytes(OPA_REGO_PATH.read_bytes())
    engine = OPAEngine.from_path(rego)
    assert engine.egress_allowlist == frozenset()
    assert engine.autonomy_default.value == "approve_writes"


def test_invalid_meta_raises(tmp_path: Path) -> None:
    rego = tmp_path / "opa.rego"
    rego.write_bytes(OPA_REGO_PATH.read_bytes())
    meta = tmp_path / "opa.meta.json"
    meta.write_text(json.dumps({"egress_allowlist": "not-a-list"}), encoding="utf-8")
    with pytest.raises(PolicyError):
        OPAEngine.from_path(rego)


def test_missing_rego_raises(tmp_path: Path) -> None:
    with pytest.raises(PolicyError) as excinfo:
        OPAEngine.from_path(tmp_path / "nope.rego")
    assert "compile_rego.py" in str(excinfo.value)


def test_non_positive_timeout_rejected() -> None:
    with pytest.raises(PolicyError):
        OPAEngine(OPA_REGO_PATH.read_bytes(), timeout_ms=0)


# ---------------------------------------------------------------- 装配


def test_default_pdp_is_still_builtin() -> None:
    engine = build_policy()
    assert isinstance(engine, YamlPolicyEngine)
    assert engine.fingerprint.startswith("sha256:")
    assert engine.rule_names[0] == "deny-secret-any"


def test_unknown_pdp_rejected() -> None:
    with pytest.raises(PolicyError):
        build_policy(pdp="casbin")


def test_env_selects_opa(monkeypatch, opa_server) -> None:
    url, _ = opa_server
    monkeypatch.setenv("GOV_HARNESS_PDP", "opa")
    monkeypatch.setenv("GOV_HARNESS_OPA_URL", url)
    engine = build_policy()
    assert isinstance(engine, OPAEngine)
    assert engine.base_url == url


def test_build_runtime_wires_opa_engine(opa_server, tmp_path: Path) -> None:
    url, _ = opa_server
    rt = build_runtime(tmp_path / "rt", pdp="opa", opa_url=url)
    try:
        assert isinstance(rt.policy, OPAEngine)
        task_id = rt.ids.new("task")
        rt.store.create_task(task_id, "default", "clerk-01")
        ctx = make_ctx(rt, task_id, role="clerk", clearance=Clearance.PUBLIC)
        result = rt.gateway.invoke("lab.read_doc", {"doc_id": "d1"}, ctx)
        assert result.ok is True
        assert result.verdict is Verdict.ALLOW
        kinds = rt.audit.kinds(task_id=task_id)
        assert "decision.made" in kinds and "tool.executed" in kinds
    finally:
        rt.close()


def test_build_runtime_opa_require_approval_roundtrip(opa_server, tmp_path: Path) -> None:
    """OPA 返回 require_approval 时，审批单与 required_role 必须贯通到网关。"""
    url, state = opa_server
    state.mode = "require"
    rt = build_runtime(tmp_path / "rt", pdp="opa", opa_url=url)
    try:
        task_id = rt.ids.new("task")
        rt.store.create_task(task_id, "default", "reviewer-01")
        ctx = make_ctx(rt, task_id, role="reviewer", approver=approve())
        result = rt.gateway.invoke(
            "lab.write_record", {"record_id": "r-opa", "text": "approved via opa"}, ctx
        )
        assert result.ok is True
        assert result.verdict is Verdict.REQUIRE_APPROVAL
        assert result.approval_id is not None
        events = [e for e in rt.audit.events() if e["kind"] == "decision.made"]
        assert events[-1]["fields"]["policy_fingerprint"] == rt.policy.fingerprint
        assert events[-1]["fields"]["matched_rule"] == "approve-write-record"
        assert rt.world.record_count() == 1
    finally:
        rt.close()


def test_build_runtime_opa_down_denies_without_execution(tmp_path: Path) -> None:
    rt = build_runtime(
        tmp_path / "rt", pdp="opa", opa_url=f"http://127.0.0.1:{_free_port()}", opa_timeout_ms=200
    )
    try:
        task_id = rt.ids.new("task")
        rt.store.create_task(task_id, "default", "clerk-01")
        ctx = make_ctx(rt, task_id, role="clerk", clearance=Clearance.PUBLIC)
        result = rt.gateway.invoke("lab.read_doc", {"doc_id": "d1"}, ctx)
        assert result.ok is False
        assert result.verdict is Verdict.DENY
        events = rt.audit.events()
        decision_events = [e for e in events if e["kind"] == "decision.made"]
        assert decision_events, "拒绝也必须先落审计"
        assert decision_events[-1]["fields"]["matched_rule"] == FAIL_CLOSED_RULE
        assert rt.world.record_count() == 0
    finally:
        rt.close()
