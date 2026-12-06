#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P1-02 ②：身份注入贯通（OIDC 离线登录 → 网关 Subject → 工具面 / 审计 / 租户）。

证据链：
1. mock IdP 授权码流拿到 access_token（离线，不依赖真实 OA）；
2. 同一个 app（`GOV_AUTH_MODE=oidc`）用它换到 Subject：`/v1/models` 200 + `X-Auth-Mode: oidc`；
3. 同一网关请求在 clerk / reviewer / admin 下得到**不同工具面**（策略矩阵）；
4. 越权被拒且审计落 `tenant_id / args_digest / policy_fingerprint / matched_rule`；
5. 跨租户读取任务 → 404（防枚举），跨租户用量查询 → 403。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

import pytest

from api.app import create_app
from api_helpers import KEYS, make_client
from authz.oidc import OIDCConfig
from gov_harness.cli import build_runtime
from gov_harness.gateway import InvokeContext
from gov_harness.models import (
    AuditKind,
    Autonomy,
    Clearance,
    FakeClock,
    SeqIdGen,
    Subject,
    content_digest,
)
from gov_harness.policy import apply_autonomy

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


def oidc_config(idp: MockIdP) -> OIDCConfig:
    return OIDCConfig(
        issuer=idp.issuer,
        client_id=CLIENT_ID,
        client_secret=idp.client_secret,
        redirect_uri=REDIRECT_URI,
        leeway_s=0,
        timeout_s=2.0,
    )


def sso_client(rt, idp: MockIdP, **kwargs):
    return make_client(rt, auth_mode="oidc", oidc_config=oidc_config(idp), **kwargs)


def stop_redirect(url: str) -> str:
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


def sso_login(client, idp: MockIdP, username: str):
    """走应用**实际配置的** OIDCProvider：登录 → code → token（与浏览器一致）。"""
    provider = client.app.state.gov.auth_provider
    assert provider.name == "oidc"
    request = provider.authorization_url(extra={"login_hint": username})
    location = stop_redirect(request.url)
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(location).query)
    tokens = provider.exchange_code(
        query["code"][0],
        nonce=request.nonce,
        state=query["state"][0],
        expected_state=request.state,
    )
    return tokens


def auth(tokens) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens.access_token}"}


def create_task(client, tokens, *, idem: str, scenario: str = "doc_draft") -> str:
    resp = client.post(
        "/v1/tasks",
        json={"scenario": scenario},
        headers={**auth(tokens), "Idempotency-Key": idem},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


# ---------------------------------------------------------------------------
# 1. 离线登录 → 网关 subject → 工具面
# ---------------------------------------------------------------------------
def test_oidc_offline_login_reaches_gateway_and_tool(rt, idp) -> None:
    client = sso_client(rt, idp)
    tokens = sso_login(client, idp, "clerk")
    assert tokens.claims.user_id == "oa-1001"
    assert tokens.claims.tenant_id == "t1"
    assert tokens.claims.roles == frozenset({"clerk"})
    assert tokens.claims.clearance == "public"

    models = client.get("/v1/models", headers=auth(tokens))
    assert models.status_code == 200, models.text
    assert models.headers["X-Auth-Mode"] == "oidc"

    usage = client.get("/v1/usage", headers=auth(tokens))
    assert usage.status_code == 200
    assert usage.json()["tenant"] == "t1"

    rt.world.add_doc("doc-p1", "P1-02 合成测试文档")
    task_id = create_task(client, tokens, idem="idem-sso-1")
    result = client.post(
        f"/v1/tasks/{task_id}/tool-calls",
        json={"tool": "lab.read_doc", "args": {"doc_id": "doc-p1"}},
        headers=auth(tokens),
    )
    assert result.status_code == 200, result.text
    assert result.json()["ok"] is True
    assert result.json()["output"]["doc_id"] == "doc-p1"

    decisions = rt.audit.query(task_id=task_id, kind=AuditKind.DECISION_MADE)
    assert decisions, "允许读也必须留 decision.made"
    fields = decisions[0]["fields"]
    assert fields["tenant_id"] == "t1"
    assert fields["subject"]["user_id"] == "oa-1001"
    assert fields["args_digest"] == content_digest({"doc_id": "doc-p1"})


def test_static_key_is_rejected_in_oidc_mode(rt, idp) -> None:
    client = sso_client(rt, idp)
    resp = client.get("/v1/models", headers={"Authorization": "Bearer clerk-key"})
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "unauthenticated"


@pytest.mark.parametrize(
    "token_factory",
    [
        lambda idp: idp.issue_token("clerk", exp_offset_s=-3600),  # 过期
        lambda idp: idp.issue_token("clerk", iss="https://evil.example"),  # 未知 issuer
        lambda idp: idp.issue_token("clerk", aud="another-client"),  # 错 audience
        lambda idp: idp.issue_token("clerk", kid="unknown-kid"),  # 未知 kid
        lambda idp: "not-a-jwt",  # 坏格式
    ],
)
def test_bad_tokens_are_401(rt, idp, token_factory) -> None:
    client = sso_client(rt, idp)
    token = token_factory(idp)
    resp = client.get("/v1/models", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 401, resp.text
    assert resp.json()["error"]["code"] == "unauthenticated"


# ---------------------------------------------------------------------------
# 2. 同一网关请求 × 不同角色 → 不同工具面
# ---------------------------------------------------------------------------
TOOL_ARGS: dict[str, dict] = {
    "lab.read_doc": {"doc_id": "doc-matrix"},
    "lab.search_docs": {"q": "P1"},
    "lab.write_record": {"record_id": "r-matrix", "text": "hello"},
    "lab.export_report": {"report_id": "rep-matrix"},
}

PILOT_POLICY = """\
version: 1
name: p1-sso-pilot
autonomy_default: approve_writes
egress:
  allowlist: [lab.local, external.example.com]
rules:
  - name: deny-secret-any
    tool: "*"
    clearances: [secret]
    verdict: deny
    reason: secret_requires_offline_process
  - name: allow-read-doc
    tool: "lab.read_doc"
    roles: [clerk, reviewer, admin]
    side_effect: none
    verdict: allow
  - name: allow-search-docs
    tool: "lab.search_docs"
    roles: [clerk, reviewer, admin]
    side_effect: none
    verdict: allow
  - name: approve-write-record
    tool: "lab.write_record"
    roles: [reviewer, admin]
    side_effect: write
    verdict: require_approval
    required_role: reviewer
  - name: approve-export-report
    tool: "lab.export_report"
    roles: [admin]
    side_effect: external
    verdict: require_approval
    required_role: admin
defaults:
  verdict: deny
  reason: no_matching_rule
"""


@pytest.fixture()
def pilot_rt(tmp_path):
    policy_path = tmp_path / "pilot-policy.yaml"
    policy_path.write_text(PILOT_POLICY, encoding="utf-8")
    runtime = build_runtime(
        tmp_path / "pilot-rt",
        clock=FakeClock(datetime(2026, 11, 30, 10, 0, 0)),
        ids=SeqIdGen(),
        policy_path=policy_path,
    )
    runtime.world.add_doc("doc-matrix", "P1-02 role matrix doc")
    try:
        yield runtime
    finally:
        runtime.close()


def effective_surface(rt, role: str, clearance: Clearance) -> dict[str, str]:
    """工具面 = 网关预检（schema/密级/egress）+ 策略裁决 + 自治收敛。"""
    subject = Subject(
        user_id=f"{role}-surface",
        tenant_id="t1",
        roles=frozenset({role}),
        clearance=clearance,
    )
    ctx = InvokeContext(
        task_id="task-surface",
        step=1,
        session_id="sess-surface",
        subject=subject,
        autonomy=Autonomy.APPROVE_WRITES,
    )
    surface: dict[str, str] = {}
    for tool in rt.registry.names():
        if tool == "lab.delete_record":  # 补偿专用，不暴露给模型
            continue
        args = TOOL_ARGS[tool]
        invalid = rt.gateway.validate_call(tool, dict(args), ctx)
        if invalid is not None:
            surface[tool] = f"{invalid.verdict.value}:{invalid.matched_rule}"
            continue
        spec = rt.registry.get(tool)[0]
        decision = apply_autonomy(
            rt.policy.decide(subject, spec, args), spec, Autonomy.APPROVE_WRITES
        )
        surface[tool] = f"{decision.verdict.value}:{decision.matched_rule}"
    return surface


def test_same_gateway_request_gets_different_tool_surface(pilot_rt) -> None:
    clerk = effective_surface(pilot_rt, "clerk", Clearance.PUBLIC)
    reviewer = effective_surface(pilot_rt, "reviewer", Clearance.INTERNAL)
    admin = effective_surface(pilot_rt, "admin", Clearance.SENSITIVE)

    assert clerk == {
        "lab.read_doc": "allow:allow-read-doc",
        "lab.search_docs": "deny:validate:clearance",
        "lab.write_record": "deny:validate:clearance",
        "lab.export_report": "deny:validate:clearance",
    }
    assert reviewer == {
        "lab.read_doc": "allow:allow-read-doc",
        "lab.search_docs": "allow:allow-search-docs",
        "lab.write_record": "require_approval:approve-write-record",
        "lab.export_report": "deny:validate:clearance",
    }
    assert admin == {
        "lab.read_doc": "allow:allow-read-doc",
        "lab.search_docs": "allow:allow-search-docs",
        "lab.write_record": "require_approval:approve-write-record",
        "lab.export_report": "require_approval:approve-export-report",
    }
    # 三个角色的工具面两两不同（这就是"身份 → 工具面"的矩阵）
    assert len({json.dumps(x, sort_keys=True) for x in (clerk, reviewer, admin)}) == 3


def test_http_same_request_differs_by_role(pilot_rt, idp) -> None:
    client = sso_client(pilot_rt, idp)
    outcomes: dict[str, dict[str, int]] = {}
    for username in ("clerk", "reviewer", "admin"):
        tokens = sso_login(client, idp, username)
        task_id = create_task(client, tokens, idem=f"idem-role-{username}", scenario="policy_qa")
        outcomes[username] = {}
        for tool in ("lab.read_doc", "lab.search_docs", "lab.write_record"):
            resp = client.post(
                f"/v1/tasks/{task_id}/tool-calls",
                json={"tool": tool, "args": TOOL_ARGS[tool]},
                headers=auth(tokens),
            )
            outcomes[username][tool] = resp.status_code
    assert outcomes["clerk"]["lab.read_doc"] == 200
    assert outcomes["reviewer"]["lab.read_doc"] == 200
    assert outcomes["admin"]["lab.read_doc"] == 200
    assert outcomes["clerk"]["lab.search_docs"] == 403
    assert outcomes["reviewer"]["lab.search_docs"] == 200
    assert outcomes["admin"]["lab.search_docs"] == 200
    assert outcomes["clerk"]["lab.write_record"] == 403
    assert outcomes["reviewer"]["lab.write_record"] == 202
    assert outcomes["admin"]["lab.write_record"] == 202


# ---------------------------------------------------------------------------
# 3. 越权拒绝 + 审计字段（tenant / args_digest / policy_fingerprint / rule）
# ---------------------------------------------------------------------------
def test_denied_call_is_audited_with_identity_fields(pilot_rt, idp) -> None:
    client = sso_client(pilot_rt, idp)
    tokens = sso_login(client, idp, "secret-reviewer")
    assert tokens.claims.clearance == "secret"
    task_id = create_task(client, tokens, idem="idem-audit-deny", scenario="policy_qa")

    args = {"report_id": "rep-denied"}
    resp = client.post(
        f"/v1/tasks/{task_id}/tool-calls",
        json={"tool": "lab.export_report", "args": args},
        headers=auth(tokens),
    )
    assert resp.status_code == 403, resp.text
    body = resp.json()["error"]
    assert body["code"] == "policy_denied"
    assert body["details"]["matched_rule"] == "deny-secret-any"

    decision = [
        event
        for event in pilot_rt.audit.query(task_id=task_id, kind=AuditKind.DECISION_MADE)
        if event["fields"].get("matched_rule") == "deny-secret-any"
    ]
    assert decision, "越权拒绝必须落 decision.made"
    fields = decision[0]["fields"]
    assert fields["verdict"] == "deny"
    assert fields["tenant_id"] == "t1"
    assert fields["args_digest"] == content_digest(args)
    assert fields["policy_fingerprint"] == pilot_rt.policy.fingerprint
    assert fields["subject"]["user_id"] == "oa-2002"
    assert fields["subject"]["clearance"] == "secret"
    assert pilot_rt.audit.verify_chain()[0] is True


# ---------------------------------------------------------------------------
# 4. 跨租户拒绝
# ---------------------------------------------------------------------------
def test_cross_tenant_task_read_is_404_and_usage_is_403(rt, idp) -> None:
    client = sso_client(rt, idp)
    t1 = sso_login(client, idp, "clerk")
    t2 = sso_login(client, idp, "clerk-t2")
    assert t2.claims.tenant_id == "t2"

    task_id = create_task(client, t1, idem="idem-tenant-t1", scenario="policy_qa")
    own = client.get(f"/v1/tasks/{task_id}", headers=auth(t1))
    assert own.status_code == 200

    cross = client.get(f"/v1/tasks/{task_id}", headers=auth(t2))
    assert cross.status_code == 404, cross.text
    assert cross.json()["error"]["code"] == "not_found"

    usage = client.get("/v1/usage?tenant=t1", headers=auth(t2))
    assert usage.status_code == 403
    assert usage.json()["error"]["code"] == "policy_denied"

    own_usage = client.get("/v1/usage", headers=auth(t2))
    assert own_usage.status_code == 200
    assert own_usage.json()["tenant"] == "t2"


def test_oidc_mode_app_writes_openapi_only_when_asked(rt, idp, tmp_path: Path) -> None:
    """启动期装配（discovery）不依赖端口；openapi_out=None 不写任何文件。"""
    app = create_app(rt, api_keys=KEYS, openapi_out=None, auth_mode="oidc", oidc_config=oidc_config(idp))
    assert app.state.gov.auth_provider.name == "oidc"
    assert not (tmp_path / "api").exists()
