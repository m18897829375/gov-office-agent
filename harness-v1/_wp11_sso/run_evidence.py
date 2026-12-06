#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P1-02 离线证据生成器（mock IdP + TestClient，不启真实端口、不连外网）。

输出：
- `_wp11_sso/evidence/oidc-offline-login.json`（脱敏后的结构化证据）
- `_wp11_sso/logs/oidc-offline-login.txt`（人读摘要）

证据内容：
1. OIDC 授权码流：discovery → authorize(302) → token → claims；
2. token 进网关：`/v1/models` 200 + `X-Auth-Mode: oidc`，工具调用 200；
3. 角色工具面矩阵（默认策略 + 试点策略/HTTP 实测）；
4. 越权拒绝 + 审计字段（tenant/args_digest/policy_fingerprint/matched_rule/subject）；
5. 跨租户拒绝（任务 404 / 用量 403）；
6. token 纪律：扫描运行目录，确认访问令牌/client_secret 未落盘。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT, ROOT / "src", ROOT / "tests"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from fastapi.testclient import TestClient  # noqa: E402

from api.app import create_app  # noqa: E402
from authz.oidc import OIDCConfig  # noqa: E402
from gov_harness.cli import build_runtime  # noqa: E402
from gov_harness.gateway import InvokeContext  # noqa: E402
from gov_harness.models import (  # noqa: E402
    AuditKind,
    Autonomy,
    Clearance,
    SeqIdGen,
    Subject,
    SystemClock,
    content_digest,
)
from gov_harness.policy import apply_autonomy  # noqa: E402
from mock_idp import MockIdP  # noqa: E402

EVIDENCE_DIR = ROOT / "_wp11_sso" / "evidence"
LOG_DIR = ROOT / "_wp11_sso" / "logs"
RUN_ROOT = EVIDENCE_DIR / "runtime"
CLIENT_ID = "gov-web"
REDIRECT_URI = "http://127.0.0.1:9999/callback"

TOOL_ARGS = {
    "lab.read_doc": {"doc_id": "doc-evidence"},
    "lab.search_docs": {"q": "P1"},
    "lab.write_record": {"record_id": "r-evidence", "text": "hello"},
    "lab.export_report": {"report_id": "rep-evidence"},
}

PILOT_POLICY = """\
version: 1
name: p1-sso-pilot-evidence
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


def login(client: TestClient, idp: MockIdP, username: str):
    provider = client.app.state.gov.auth_provider
    request = provider.authorization_url(extra={"login_hint": username})
    location = stop_redirect(request.url)
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(location).query)
    tokens = provider.exchange_code(
        query["code"][0],
        nonce=request.nonce,
        state=query["state"][0],
        expected_state=request.state,
    )
    safe_redirect = location.replace(query["code"][0], "<code-redacted>")
    return tokens, {
        "authorization_url_sha256": "sha256:" + hashlib.sha256(request.url.encode()).hexdigest(),
        "authorize_redirect": safe_redirect,
        "state_present": bool(query["state"][0]),
        "code_redacted": True,
    }


def auth(tokens) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens.access_token}"}


def oidc_config(idp: MockIdP) -> OIDCConfig:
    return OIDCConfig(
        issuer=idp.issuer,
        client_id=CLIENT_ID,
        client_secret=idp.client_secret,
        redirect_uri=REDIRECT_URI,
        leeway_s=0,
        timeout_s=2.0,
    )


def create_task(client: TestClient, tokens, idem: str) -> str:
    resp = client.post(
        "/v1/tasks",
        json={"scenario": "policy_qa"},
        headers={**auth(tokens), "Idempotency-Key": idem},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def effective_surface(rt, role: str, clearance: Clearance) -> dict[str, str]:
    subject = Subject(
        user_id=f"{role}-evidence",
        tenant_id="t1",
        roles=frozenset({role}),
        clearance=clearance,
    )
    ctx = InvokeContext(
        task_id="task-surface-evidence",
        step=1,
        session_id="sess-surface",
        subject=subject,
        autonomy=Autonomy.APPROVE_WRITES,
    )
    out: dict[str, str] = {}
    for tool in rt.registry.names():
        if tool == "lab.delete_record":
            continue
        args = TOOL_ARGS[tool]
        invalid = rt.gateway.validate_call(tool, dict(args), ctx)
        if invalid is not None:
            out[tool] = f"{invalid.verdict.value}:{invalid.matched_rule}"
            continue
        spec = rt.registry.get(tool)[0]
        decision = apply_autonomy(
            rt.policy.decide(subject, spec, args), spec, Autonomy.APPROVE_WRITES
        )
        out[tool] = f"{decision.verdict.value}:{decision.matched_rule}"
    return out


def scan_for_leaks(root: Path, needles: dict[str, str]) -> list[str]:
    leaked: list[str] = []
    files = [path for path in root.rglob("*") if path.is_file()]
    for path in files:
        raw = path.read_bytes()
        for name, value in needles.items():
            if value and value.encode() in raw:
                leaked.append(f"{path.relative_to(root)}::{name}")
    return leaked


def main() -> int:
    if RUN_ROOT.exists():
        shutil.rmtree(RUN_ROOT)
    RUN_ROOT.mkdir(parents=True, exist_ok=True)
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    pilot_policy_path = EVIDENCE_DIR / "pilot-policy.yaml"
    pilot_policy_path.write_text(PILOT_POLICY, encoding="utf-8")

    idp = MockIdP(client_id=CLIENT_ID).start()
    rt = build_runtime(
        RUN_ROOT / "default-rt",
        clock=SystemClock(),
        ids=SeqIdGen(),
        policy_path=ROOT / "policy" / "policy.yaml",
    )
    pilot_rt = build_runtime(
        RUN_ROOT / "pilot-rt",
        clock=SystemClock(),
        ids=SeqIdGen(),
        policy_path=pilot_policy_path,
    )
    rt.world.add_doc("doc-evidence", "P1-02 证据文档")
    pilot_rt.world.add_doc("doc-evidence", "P1-02 证据文档")

    app = create_app(rt, api_keys={}, openapi_out=None, auth_mode="oidc", oidc_config=oidc_config(idp))
    client = TestClient(app)
    pilot_app = create_app(
        pilot_rt, api_keys={}, openapi_out=None, auth_mode="oidc", oidc_config=oidc_config(idp)
    )
    pilot_client = TestClient(pilot_app)

    evidence: dict[str, object] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "mock-idp-offline",
        "issuer": idp.issuer,
    }

    try:
        # 1) 登录 → subject → 工具面
        tokens, login_meta = login(client, idp, "clerk")
        task_id = create_task(client, tokens, "idem-evidence-sso")
        tool_call = client.post(
            f"/v1/tasks/{task_id}/tool-calls",
            json={"tool": "lab.read_doc", "args": {"doc_id": "doc-evidence"}},
            headers=auth(tokens),
        )
        models = client.get("/v1/models", headers=auth(tokens))
        usage = client.get("/v1/usage", headers=auth(tokens))
        discovery = client.app.state.gov.auth_provider.discovery
        evidence["oidc_login"] = {
            **login_meta,
            "discovery": {
                "issuer": discovery.issuer,
                "authorization_endpoint": discovery.authorization_endpoint,
                "token_endpoint": discovery.token_endpoint,
                "jwks_uri": discovery.jwks_uri,
                "id_token_signing_alg_values_supported": ["RS256"],
            },
            "token_set": tokens.to_dict(),  # 默认脱敏
            "gateway": {
                "models_status": models.status_code,
                "x_auth_mode": models.headers.get("X-Auth-Mode"),
                "usage_status": usage.status_code,
                "usage_tenant": usage.json().get("tenant"),
                "tool_call_status": tool_call.status_code,
                "tool_call_ok": tool_call.json().get("ok"),
            },
        }

        # 2) 角色工具面矩阵
        matrix = {
            role: effective_surface(rt, role, clearance)
            for role, clearance in (
                ("clerk", Clearance.PUBLIC),
                ("reviewer", Clearance.INTERNAL),
                ("admin", Clearance.SENSITIVE),
            )
        }
        pilot_matrix = {
            role: effective_surface(pilot_rt, role, clearance)
            for role, clearance in (
                ("clerk", Clearance.PUBLIC),
                ("reviewer", Clearance.INTERNAL),
                ("admin", Clearance.SENSITIVE),
            )
        }
        http_outcomes: dict[str, dict[str, int]] = {}
        for username in ("clerk", "reviewer", "admin"):
            role_tokens, _ = login(pilot_client, idp, username)
            role_task = create_task(pilot_client, role_tokens, f"idem-evidence-role-{username}")
            http_outcomes[username] = {}
            for tool in ("lab.read_doc", "lab.search_docs", "lab.write_record"):
                resp = pilot_client.post(
                    f"/v1/tasks/{role_task}/tool-calls",
                    json={"tool": tool, "args": TOOL_ARGS[tool]},
                    headers=auth(role_tokens),
                )
                http_outcomes[username][tool] = resp.status_code
        evidence["role_tool_surface"] = {
            "shipped_policy": matrix,
            "pilot_policy": pilot_matrix,
            "pilot_policy_file": str(pilot_policy_path.relative_to(ROOT)),
            "http_same_request_by_role": http_outcomes,
        }

        # 3) 越权拒绝 + 审计
        secret_tokens, _ = login(pilot_client, idp, "secret-reviewer")
        secret_task = create_task(pilot_client, secret_tokens, "idem-evidence-deny")
        denied_args = {"report_id": "rep-evidence-denied"}
        denied = pilot_client.post(
            f"/v1/tasks/{secret_task}/tool-calls",
            json={"tool": "lab.export_report", "args": denied_args},
            headers=auth(secret_tokens),
        )
        decision = [
            event
            for event in pilot_rt.audit.query(
                task_id=secret_task, kind=AuditKind.DECISION_MADE
            )
            if event["fields"].get("matched_rule") == "deny-secret-any"
        ][0]
        evidence["denied_operation"] = {
            "http_status": denied.status_code,
            "error": denied.json().get("error"),
            "audit": {
                "kind": "decision.made",
                "tenant_id": decision["fields"].get("tenant_id"),
                "args_digest": decision["fields"].get("args_digest"),
                "expected_args_digest": content_digest(denied_args),
                "policy_fingerprint": decision["fields"].get("policy_fingerprint"),
                "expected_policy_fingerprint": pilot_rt.policy.fingerprint,
                "matched_rule": decision["fields"].get("matched_rule"),
                "subject": decision["fields"].get("subject"),
                "chain_ok": pilot_rt.audit.verify_chain()[0],
            },
        }

        # 4) 跨租户
        t1_tokens, _ = login(client, idp, "clerk")
        t2_tokens, _ = login(client, idp, "clerk-t2")
        t1_task = create_task(client, t1_tokens, "idem-evidence-tenant")
        own = client.get(f"/v1/tasks/{t1_task}", headers=auth(t1_tokens))
        cross = client.get(f"/v1/tasks/{t1_task}", headers=auth(t2_tokens))
        cross_usage = client.get("/v1/usage?tenant=t1", headers=auth(t2_tokens))
        own_usage = client.get("/v1/usage", headers=auth(t2_tokens))
        evidence["cross_tenant"] = {
            "own_task_status": own.status_code,
            "cross_task_status": cross.status_code,
            "cross_task_code": cross.json().get("error", {}).get("code"),
            "cross_usage_status": cross_usage.status_code,
            "cross_usage_code": cross_usage.json().get("error", {}).get("code"),
            "t2_own_usage_status": own_usage.status_code,
            "t2_own_usage_tenant": own_usage.json().get("tenant"),
        }

        # 5) token 纪律：扫描运行目录
        needles = {
            "access_token": tokens.access_token,
            "id_token": tokens.id_token or "",
            "client_secret": idp.client_secret,
        }
        leaks = scan_for_leaks(RUN_ROOT, needles)
        audit_text = (RUN_ROOT / "default-rt" / "audit.jsonl").read_text(encoding="utf-8")
        evidence["token_discipline"] = {
            "scanned_runtime": str(RUN_ROOT.relative_to(ROOT)),
            "leaks": leaks,
            "audit_contains_access_token": tokens.access_token in audit_text,
            "audit_contains_client_secret": idp.client_secret in audit_text,
            "startup_print": "stdout only (scripts/web_server.py::print_startup_identity)",
        }
    finally:
        rt.close()
        pilot_rt.close()
        idp.stop()

    out_json = EVIDENCE_DIR / "oidc-offline-login.json"
    out_json.write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    lines = [
        "# P1-02 OIDC 离线证据（mock IdP，令牌已脱敏）",
        "",
        f"- issuer: {evidence['issuer']}",
        f"- gateway: `{evidence['oidc_login']['gateway']}`",  # type: ignore[index]
        f"- claims: `{evidence['oidc_login']['token_set']['claims']}`",  # type: ignore[index]
        "",
        "## 角色工具面（试点策略）",
    ]
    for role, surface in evidence["role_tool_surface"]["pilot_policy"].items():  # type: ignore[index]
        lines.append(f"- {role}: `{surface}`")
    lines += [
        "",
        "## 越权拒绝",
        f"- HTTP {evidence['denied_operation']['http_status']}",  # type: ignore[index]
        f"- audit: `{evidence['denied_operation']['audit']}`",  # type: ignore[index]
        "",
        "## 跨租户",
        f"- `{evidence['cross_tenant']}`",  # type: ignore[index]
        "",
        "## token 纪律",
        f"- leaks: {evidence['token_discipline']['leaks']}",  # type: ignore[index]
        "",
        f"完整 JSON：`{out_json.relative_to(ROOT)}`",
    ]
    out_txt = LOG_DIR / "oidc-offline-login.txt"
    out_txt.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
