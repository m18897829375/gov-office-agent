#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T-23 门禁检查器测试（scripts/check_gating.py）。

覆盖：全关 PASS、启用但缺门禁 FAIL、四项门禁逐项缺失、供应链、输入错误 fail-closed、
以及一个**回归**：门禁块缺失时不许 fail-open（曾经会：ok=False 但 violations 为空）。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
import yaml

HARNESS = Path(__file__).resolve().parents[1]
REPO = HARNESS.parent
SCRIPT = HARNESS / "scripts" / "check_gating.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("check_gating_mod", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


check_gating = _load_module()

POLICY_JSON = HARNESS / "policy" / "policy.rules.json"
EVIDENCE_OK = "harness-v1/eval/regressions/cases.json"


# ----------------------------------------------------------------------
# 夹具
# ----------------------------------------------------------------------


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def closed_profile(tmp_path: Path) -> Path:
    """多 Agent 行全部显式关闭。"""
    rows = [
        {"id": "subagent", "disabled": True},
        {"id": "tool-subagent", "disabled": True},
        {"id": "agent-team", "disabled": True},
        {"id": "tool-workflow", "disabled": True},
        {"id": "ptc-runtime", "disabled": True},
        {
            "insert": [
                {
                    "id": "mcp-deterministic-lab",
                    "name": "@deepseek-ai/dsh-mcp-client",
                    "config": {"serverName": "deterministic-lab"},
                }
            ]
        },
    ]
    return _write(tmp_path / "closed.yml", yaml.safe_dump(rows, allow_unicode=True, sort_keys=False))


def enabled_profile(tmp_path: Path, *, server: str = "deterministic-lab") -> Path:
    rows = [
        {"id": "subagent", "disabled": False},
        {"id": "agent-team", "disabled": True},
        {
            "insert": [
                {
                    "id": "mcp-deterministic-lab",
                    "name": "@deepseek-ai/dsh-mcp-client",
                    "config": {"serverName": server},
                }
            ]
        },
    ]
    return _write(tmp_path / "enabled.yml", yaml.safe_dump(rows, allow_unicode=True, sort_keys=False))


def make_gating(
    tmp_path: Path,
    *,
    satisfied: dict[str, bool] | None = None,
    denylist: list[str] | None = None,
    evidence: dict[str, list[str]] | None = None,
    budget_scope: str = "root",
    audit_fields: list[str] | None = None,
    drop_gate: str | None = None,
) -> Path:
    satisfied = satisfied or {}
    evidence = evidence or {}
    gates: dict[str, dict] = {}
    defaults = {
        "finish_orchestrator_only": {
            "satisfied": True,
            "finish_tool_denylist": denylist
            if denylist is not None
            else ["finish", "mcp__deterministic-lab__finish"],
            "evidence": evidence.get("finish_orchestrator_only", [EVIDENCE_OK]),
        },
        "unified_policy": {
            "satisfied": True,
            "evidence": evidence.get("unified_policy", [EVIDENCE_OK]),
        },
        "root_scope_budget": {
            "satisfied": True,
            "budget_scope": budget_scope,
            "evidence": evidence.get("root_scope_budget", [EVIDENCE_OK]),
        },
        "audit_correlation": {
            "satisfied": True,
            "audit_fields": audit_fields
            if audit_fields is not None
            else ["parent_session_id", "root_task_id"],
            "evidence": evidence.get("audit_correlation", [EVIDENCE_OK]),
        },
    }
    for gate, block in defaults.items():
        if drop_gate == gate:
            continue
        block = dict(block)
        if gate in satisfied:
            block["satisfied"] = satisfied[gate]
        gates[gate] = block
    payload = {"version": 1, "enabled": True, "rollout_stage": "read_only", "gates": gates}
    return _write(tmp_path / "gating.yaml", yaml.safe_dump(payload, allow_unicode=True, sort_keys=False))


def make_env(tmp_path: Path, *, omit: tuple[str, ...] = (), **overrides: str) -> Path:
    kv = {
        "GOV_POLICY_JSON": str(POLICY_JSON),
        "GOV_APPROVAL_POLICY_JSON": str(POLICY_JSON),
        "GOV_DEFER_APPROVAL": "1",
        "GOV_MAX_TOOL_CALLS": "200",
        "GOV_MAX_DENIES": "8",
        "GOV_EXEC_AUDIT_PATH": str(tmp_path / "audit.ndjson"),
    }
    kv.update(overrides)
    for key in omit:
        kv.pop(key, None)
    text = "\n".join(f"{k}={v}" for k, v in kv.items()) + "\n"
    return _write(tmp_path / "env.valid", text)


L1_SOURCE = HARNESS / "plugins" / "gov-pre-execute" / "lib" / "index.js"


def run_check(profile: Path, gating: Path | None = None, env: Path | None = None, **kwargs):
    l1_source = kwargs.pop("l1_source_path", L1_SOURCE)
    return check_gating.check_profile(
        profile_path=profile,
        allowlist_path=kwargs.pop("allowlist", HARNESS / "supply" / "allowlist.yaml"),
        gating_path=gating,
        env_file=env,
        repo_root=REPO,
        l1_source_path=l1_source,
    )


def codes(report: dict) -> set[str]:
    return {v["code"] for v in report["violations"]}


# ----------------------------------------------------------------------
# 1) 全关 → PASS
# ----------------------------------------------------------------------


def test_closed_profile_passes(tmp_path: Path) -> None:
    report = run_check(closed_profile(tmp_path))
    assert report["ok"] is True
    assert report["multi_agent"]["enabled"] is False
    assert report["violations"] == []
    assert all(report["gates"][g]["ok"] for g in check_gating.GATE_IDS)
    assert report["checks"]["mcp_allowlisted"] is True


@pytest.mark.skipif(
    not (HARNESS / "spike" / "m2-closed" / "profile" / "cordis.patch.yml").is_file(),
    reason="离线包不含 spike/ 实验产物；真实 profile 仅开发机存在",
)
def test_real_m2_closed_profile_passes() -> None:
    profile = HARNESS / "spike" / "m2-closed" / "profile" / "cordis.patch.yml"
    report = run_check(profile)
    assert report["ok"] is True
    assert report["multi_agent"]["enabled"] is False


# ----------------------------------------------------------------------
# 2) 启用但缺门禁
# ----------------------------------------------------------------------


def test_enabled_without_gating_fails(tmp_path: Path) -> None:
    report = run_check(enabled_profile(tmp_path))
    assert report["ok"] is False
    assert "GATING_REQUIRED" in codes(report)
    assert report["multi_agent"]["enabled"] is True
    assert report["multi_agent"]["enabled_ids"] == ["subagent"]


def test_enabled_with_all_gates_passes(tmp_path: Path) -> None:
    report = run_check(
        enabled_profile(tmp_path), gating=make_gating(tmp_path), env=make_env(tmp_path)
    )
    assert report["ok"] is True, report["violations"]
    assert report["checks"]["policy_same_file"] is True
    assert report["checks"]["defer_approval"] is True
    assert report["checks"]["deny_limits"] is True
    assert report["checks"]["audit_path"] is True


# ----------------------------------------------------------------------
# 3) 门禁逐项缺失
# ----------------------------------------------------------------------


def test_gate_block_missing_is_a_violation_not_failopen(tmp_path: Path) -> None:
    """回归：块缺失必须落违规，否则 report.ok 会误算成 True。"""
    report = run_check(
        enabled_profile(tmp_path),
        gating=make_gating(tmp_path, drop_gate="finish_orchestrator_only"),
        env=make_env(tmp_path),
    )
    assert report["ok"] is False
    assert "GATE_UNSATISFIED" in codes(report)
    assert report["gates"]["finish_orchestrator_only"]["ok"] is False


def test_gate_satisfied_false_fails(tmp_path: Path) -> None:
    report = run_check(
        enabled_profile(tmp_path),
        gating=make_gating(tmp_path, satisfied={"unified_policy": False}),
        env=make_env(tmp_path),
    )
    assert report["ok"] is False
    assert "GATE_UNSATISFIED" in codes(report)


def test_evidence_missing_fails(tmp_path: Path) -> None:
    report = run_check(
        enabled_profile(tmp_path),
        gating=make_gating(
            tmp_path, evidence={"audit_correlation": ["harness-v1/does/not/exist.json"]}
        ),
        env=make_env(tmp_path),
    )
    assert report["ok"] is False
    assert "EVIDENCE_MISSING" in codes(report)


def test_finish_denylist_incomplete_fails(tmp_path: Path) -> None:
    report = run_check(
        enabled_profile(tmp_path),
        gating=make_gating(tmp_path, denylist=["finish"]),
        env=make_env(tmp_path),
    )
    assert report["ok"] is False
    assert "FINISH_DENYLIST_INCOMPLETE" in codes(report)


# ----------------------------------------------------------------------
# 4) G2 策略统一
# ----------------------------------------------------------------------


def test_policy_missing_fails(tmp_path: Path) -> None:
    env = make_env(tmp_path, GOV_POLICY_JSON=str(tmp_path / "nope.json"))
    report = run_check(enabled_profile(tmp_path), gating=make_gating(tmp_path), env=env)
    assert report["ok"] is False
    assert "POLICY_MISSING" in codes(report)


def test_policy_split_fails(tmp_path: Path) -> None:
    other = _write(tmp_path / "other.json", '{"rules": []}\n')
    env = make_env(tmp_path, GOV_APPROVAL_POLICY_JSON=str(other))
    report = run_check(enabled_profile(tmp_path), gating=make_gating(tmp_path), env=env)
    assert report["ok"] is False
    assert "POLICY_SPLIT" in codes(report)


def test_defer_approval_missing_fails(tmp_path: Path) -> None:
    env = make_env(tmp_path, omit=("GOV_DEFER_APPROVAL",))
    report = run_check(enabled_profile(tmp_path), gating=make_gating(tmp_path), env=env)
    assert report["ok"] is False
    assert "DEFER_APPROVAL_MISSING" in codes(report)


# ----------------------------------------------------------------------
# 5) G3 预算按 root
# ----------------------------------------------------------------------


def test_deny_limit_missing_fails(tmp_path: Path) -> None:
    env = make_env(tmp_path, omit=("GOV_MAX_DENIES",))
    report = run_check(enabled_profile(tmp_path), gating=make_gating(tmp_path), env=env)
    assert report["ok"] is False
    assert "DENY_LIMIT_MISSING" in codes(report)


def test_budget_scope_not_root_fails(tmp_path: Path) -> None:
    report = run_check(
        enabled_profile(tmp_path),
        gating=make_gating(tmp_path, budget_scope="session"),
        env=make_env(tmp_path),
    )
    assert report["ok"] is False
    assert "BUDGET_SCOPE_NOT_ROOT" in codes(report)


# ----------------------------------------------------------------------
# 6) G4 审计可关联
# ----------------------------------------------------------------------


def test_audit_path_missing_fails(tmp_path: Path) -> None:
    env = make_env(tmp_path, omit=("GOV_EXEC_AUDIT_PATH",))
    report = run_check(enabled_profile(tmp_path), gating=make_gating(tmp_path), env=env)
    assert report["ok"] is False
    assert "AUDIT_PATH_MISSING" in codes(report)


def test_audit_fields_incomplete_fails(tmp_path: Path) -> None:
    report = run_check(
        enabled_profile(tmp_path),
        gating=make_gating(tmp_path, audit_fields=["parent_session_id"]),
        env=make_env(tmp_path),
    )
    assert report["ok"] is False
    assert "AUDIT_FIELDS_INCOMPLETE" in codes(report)


# ----------------------------------------------------------------------
# 7) 供应链
# ----------------------------------------------------------------------


def test_unauthorized_mcp_server_fails(tmp_path: Path) -> None:
    report = run_check(enabled_profile(tmp_path, server="rogue-server"))
    assert report["ok"] is False
    assert "UNAUTHORIZED_SERVER" in codes(report)
    assert report["checks"]["mcp_allowlisted"] is False


# ----------------------------------------------------------------------
# 8) 输入错误 fail-closed + CLI 退出码/可复现
# ----------------------------------------------------------------------


def test_invalid_profile_yaml_exits_2(tmp_path: Path) -> None:
    bad = _write(tmp_path / "bad.yml", "id: [unclosed\n")
    assert check_gating.main(["--profile", str(bad)]) == check_gating.EXIT_INPUT


def test_missing_profile_exits_2(tmp_path: Path) -> None:
    missing = tmp_path / "nope.yml"
    assert check_gating.main(["--profile", str(missing)]) == check_gating.EXIT_INPUT


def test_cli_exit_codes(tmp_path: Path) -> None:
    closed = closed_profile(tmp_path)
    assert check_gating.main(["--profile", str(closed)]) == check_gating.EXIT_OK

    enabled = enabled_profile(tmp_path)
    assert check_gating.main(["--profile", str(enabled)]) == check_gating.EXIT_VIOLATION

    ok_env = make_env(tmp_path)
    gating = make_gating(tmp_path)
    assert (
        check_gating.main(
            ["--profile", str(enabled), "--gating", str(gating), "--env-file", str(ok_env)]
        )
        == check_gating.EXIT_OK
    )


def test_explain_output_is_deterministic(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    profile = closed_profile(tmp_path)
    assert check_gating.main(["--profile", str(profile), "--explain"]) == check_gating.EXIT_OK
    first = capsys.readouterr().out
    assert check_gating.main(["--profile", str(profile), "--explain"]) == check_gating.EXIT_OK
    second = capsys.readouterr().out
    assert first == second
    for gate in check_gating.GATE_IDS:
        assert gate in first


def test_report_json_written(tmp_path: Path) -> None:
    out = tmp_path / "report.json"
    profile = enabled_profile(tmp_path)
    assert check_gating.main(["--profile", str(profile), "--report", str(out), "--json"]) == 1
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["ok"] is False
    assert payload["multi_agent"]["enabled"] is True
    assert "GATING_REQUIRED" in {v["code"] for v in payload["violations"]}


# ----------------------------------------------------------------------
# T38：G1/G3 必须"有实现"，只写 gating.yaml 声明不再能通过
# ----------------------------------------------------------------------


def test_real_l1_source_reports_g1_g3_implemented(tmp_path: Path) -> None:
    report = run_check(closed_profile(tmp_path))
    assert report["checks"]["g1_implemented"] is True
    assert report["checks"]["g3_implemented"] is True


def test_enabled_with_all_gates_passes_only_with_real_implementation(tmp_path: Path) -> None:
    report = run_check(
        enabled_profile(tmp_path), gating=make_gating(tmp_path), env=make_env(tmp_path)
    )
    assert report["ok"] is True, report["violations"]
    assert report["checks"]["g1_implemented"] is True
    assert report["checks"]["g3_implemented"] is True


def test_declaration_without_implementation_fails(tmp_path: Path) -> None:
    stub = tmp_path / "l1-stub.js"
    stub.write_text("// no gating implementation here\nexport function apply() {}\n", encoding="utf-8")
    report = run_check(
        enabled_profile(tmp_path),
        gating=make_gating(tmp_path),
        env=make_env(tmp_path),
        l1_source_path=stub,
    )
    assert report["ok"] is False
    assert "G1_NOT_IMPLEMENTED" in codes(report)
    assert "G3_NOT_IMPLEMENTED" in codes(report)
    assert report["checks"]["g1_implemented"] is False
    assert report["checks"]["g3_implemented"] is False
    assert report["gates"]["finish_orchestrator_only"]["ok"] is False
    assert report["gates"]["root_scope_budget"]["ok"] is False


def test_partial_implementation_only_g1_fails_g3(tmp_path: Path) -> None:
    partial = tmp_path / "l1-partial.js"
    partial.write_text(
        "const DENY_FINISH_SUBAGENT = 'X';\nconst GOV_G1_FINISH_TOOLS = 1;\nfunction subagentLineage() {}\n",
        encoding="utf-8",
    )
    report = run_check(
        enabled_profile(tmp_path),
        gating=make_gating(tmp_path),
        env=make_env(tmp_path),
        l1_source_path=partial,
    )
    assert report["ok"] is False
    assert "G1_NOT_IMPLEMENTED" not in codes(report)
    assert "G3_NOT_IMPLEMENTED" in codes(report)
    assert report["checks"]["g1_implemented"] is True
    assert report["checks"]["g3_implemented"] is False
