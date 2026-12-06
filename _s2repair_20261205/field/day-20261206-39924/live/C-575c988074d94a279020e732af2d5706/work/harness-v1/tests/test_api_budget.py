#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""API 侧预算熔断与用量查询的测试（T31）。

覆盖：未配置预算不改变行为、80% 告警响应头、100% 熔断 429（且不产生调用行）、
跨租户用量查询的角色门、审批执行路径也计费、账本跨进程恢复。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from api_helpers import bearer, call_tool, error_code, make_client, task_id

from obs.cost import BudgetLedger, BudgetLimits, TenantLimit

ROOT = Path(__file__).resolve().parents[1]

LIMITS = """
version: 1
calibrated: false
defaults:
  daily_tokens: 1000000
  daily_cost: 0
tenants:
  t1:
    daily_tokens: 1000
    daily_cost: 0
    warn_at: 0.8
"""


def _limits(tmp_path: Path) -> BudgetLimits:
    p = tmp_path / "limits.yaml"
    p.write_text(LIMITS, encoding="utf-8")
    return BudgetLimits.from_path(p)


def _ledger(tmp_path: Path) -> BudgetLedger:
    return BudgetLedger(tmp_path / "budget.db", _limits(tmp_path))


def test_usage_without_budget_is_unlimited(rt) -> None:
    client = make_client(rt)
    resp = client.get("/v1/usage", headers=bearer("clerk-key"))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["tenant"] == "t1"
    assert body["limited"] is False
    assert body["reasons"] == ["no_budget_configured"]

    # 未配置预算时调用成功且没有告警头
    tid = task_id(client, "clerk-key", idem="idem-nobudget")
    resp = call_tool(client, tid, "lab.read_doc", {"doc_id": "d1"}, key="clerk-key")
    assert resp.status_code == 200, resp.text
    assert "X-Budget-Warning" not in resp.headers


def test_warn_adds_budget_warning_header(rt, tmp_path: Path) -> None:
    ledger = _ledger(tmp_path)
    ledger.charge("t1", tokens_out=900)  # 900/1000 = 90% → warn
    client = make_client(rt, budget_ledger=ledger)
    tid = task_id(client, "clerk-key", idem="idem-warn")
    resp = call_tool(client, tid, "lab.read_doc", {"doc_id": "d1"}, key="clerk-key")
    assert resp.status_code == 200, resp.text
    assert resp.headers.get("X-Budget-Warning") == "0.900"
    ledger.close()


def test_block_returns_429_and_does_not_invoke(rt, tmp_path: Path) -> None:
    ledger = _ledger(tmp_path)
    ledger.charge("t1", tokens_out=1000)  # 100%
    client = make_client(rt, budget_ledger=ledger)
    tid = task_id(client, "clerk-key", idem="idem-block")
    before = len(rt.store.list_tool_calls(task_id=tid))
    resp = call_tool(client, tid, "lab.read_doc", {"doc_id": "d1"}, key="clerk-key")
    assert resp.status_code == 429, resp.text
    body = resp.json()["error"]
    assert body["code"] == "budget_exhausted"
    assert body["details"]["scope"] == "tenant"
    assert body["details"]["limit"]["daily_tokens"] == 1000
    after = len(rt.store.list_tool_calls(task_id=tid))
    assert after == before, "被预算拒绝时不得产生调用行"
    ledger.close()


def test_usage_cross_tenant_requires_admin(rt, tmp_path: Path) -> None:
    ledger = _ledger(tmp_path)
    client = make_client(rt, budget_ledger=ledger)
    denied = client.get("/v1/usage?tenant=t2", headers=bearer("clerk-key"))
    assert denied.status_code == 403
    assert error_code(denied) == "policy_denied"
    ok = client.get("/v1/usage?tenant=t2", headers=bearer("admin-key"))
    assert ok.status_code == 200, ok.text
    assert ok.json()["tenant"] == "t2"
    ledger.close()


def test_usage_reports_charges_and_status(rt, tmp_path: Path) -> None:
    ledger = _ledger(tmp_path)
    ledger.charge("t1", tokens_out=400, source="test")
    client = make_client(rt, budget_ledger=ledger)
    body = client.get("/v1/usage", headers=bearer("clerk-key")).json()
    assert body["tokens"] == 400
    assert body["charges"] == 1
    assert body["status"] == "allow"
    assert body["limit"]["daily_tokens"] == 1000
    ledger.close()


def test_approval_execution_is_charged(rt, tmp_path: Path) -> None:
    ledger = _ledger(tmp_path)
    client = make_client(rt, budget_ledger=ledger)
    tid = task_id(client, "reviewer-key", idem="idem-ap-charge")
    resp = call_tool(
        client, tid, "lab.write_record", {"record_id": "r1", "text": "x"}, key="reviewer-key"
    )
    assert resp.status_code == 202, resp.text
    approval_id = resp.json()["approval_id"]
    decided = client.post(
        f"/v1/approvals/{approval_id}/decide",
        json={"decision": "approve"},
        headers=bearer("reviewer-key"),
    )
    assert decided.status_code == 200, decided.text
    snap = ledger.snapshot("t1")
    assert snap["charges"] >= 1
    ledger.close()


def test_budget_ledger_survives_restart(rt, tmp_path: Path) -> None:
    limits = _limits(tmp_path)
    db = tmp_path / "budget.db"
    first = BudgetLedger(db, limits)
    first.charge("t1", tokens_out=1000)
    first.close()

    # 新进程语义：重建账本 + 重建 app，仍是 block
    second = BudgetLedger(db, limits)
    client = make_client(rt, budget_ledger=second)
    tid = task_id(client, "clerk-key", idem="idem-restart")
    resp = call_tool(client, tid, "lab.read_doc", {"doc_id": "d1"}, key="clerk-key")
    assert resp.status_code == 429
    second.close()


def test_task_token_budget_enforced(rt) -> None:
    """任务级 max_tokens（08 里已有字段）必须真的生效，而不只是存着。"""
    from gov_harness.trajectory import read_trajectory

    client = make_client(rt)
    tid = task_id(client, "clerk-key", idem="idem-task-tok", budget={"max_tokens": 1})
    first = call_tool(client, tid, "lab.read_doc", {"doc_id": "d1"}, key="clerk-key")
    assert first.status_code == 200, first.text
    rows = read_trajectory(rt.root / "trajectory.jsonl", task_id=tid)
    used = sum(int(r.get("tokens") or 0) for r in rows)
    assert used > 0, "工具必须报告 tokens，否则任务级 token 预算无法生效"

    second = call_tool(client, tid, "lab.read_doc", {"doc_id": "d2"}, key="clerk-key")
    assert second.status_code == 429, second.text
    body = second.json()["error"]
    assert body["code"] == "budget_exhausted"
    assert body["details"]["scope"] == "task"


def test_daily_limit_default_unlimited_for_other_tenant(rt, tmp_path: Path) -> None:
    limits = BudgetLimits(defaults=TenantLimit(daily_tokens=None), tenants={})
    ledger = BudgetLedger(tmp_path / "b.db", limits)
    snap = ledger.check("t9")
    assert snap["status"] == "allow" and snap["limited"] is False
    ledger.close()


def test_committed_openapi_contains_usage_endpoint() -> None:
    """契约文件必须与运行时一致：`/v1/usage` 已登记；C3 新增场景 path 按派生计数。"""
    from api.scenarios import DEFERRED_APPROVAL_PATHS, SCENARIO_PATHS

    spec = json.loads((ROOT / "api" / "openapi.json").read_text(encoding="utf-8"))
    assert "/v1/usage" in spec["paths"]
    assert len(spec["paths"]) == 13 + len(SCENARIO_PATHS) + len(DEFERRED_APPROVAL_PATHS)


def test_runtime_openapi_contains_usage_endpoint(rt) -> None:
    client = make_client(rt)
    spec = client.get("/openapi.json").json()
    assert "/v1/usage" in spec["paths"]
    params = spec["paths"]["/v1/usage"]["get"].get("parameters", [])
    assert any(p.get("name") == "tenant" for p in params)

