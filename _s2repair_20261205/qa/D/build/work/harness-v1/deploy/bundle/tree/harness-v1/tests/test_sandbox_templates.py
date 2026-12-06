"""T36：沙箱模板与目标主机清单的静态契约测试。

这些测试**只保证模板自洽与关键项存在**；模板是否在目标主机生效，必须按
`target-host-checklist.md` 实测 —— 本文件不得被误读为"沙箱已验证"。
"""

from __future__ import annotations

from pathlib import Path

import yaml

HARNESS = Path(__file__).resolve().parents[1]
SANDBOX = HARNESS / "sandbox"


def _patch_rows() -> list[dict]:
    doc = yaml.safe_load((SANDBOX / "cordis.sandbox.patch.yml").read_text(encoding="utf-8"))
    assert isinstance(doc, list), "patch must be a YAML list"
    return doc


def test_patch_rows_have_ids_and_expected_governance_rows() -> None:
    rows = _patch_rows()
    ids = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        if row.get("id"):
            ids.add(row["id"])
        for nested in row.get("insert") or []:
            if isinstance(nested, dict) and nested.get("id"):
                ids.add(nested["id"])
    required = {
        "llm-pi-ai",
        "agent-default-model",
        "tool-sandbox-policy",
        "tool-sandbox-local",
        "tool-call-timeout-policy",
        "session-checkpoint-policy",
        "session-persistence-jsonl",
        "mcp-deterministic-lab",
        "gov-pre-execute",
        "gov-approval",
    }
    missing = required - ids
    assert not missing, f"missing rows: {sorted(missing)}"


def test_minimal_tool_surface_disables_shell_web_delegation() -> None:
    rows = _patch_rows()
    disabled = {row["id"] for row in rows if row.get("id") and row.get("disabled") is True}
    for must in {"tool-bash", "tool-pwsh", "web", "tool-web", "tool-subagent", "tool-agent-team", "tool-workflow"}:
        assert must in disabled, f"{must} must be disabled in the production template"


def test_l1_l2_plugins_are_inserted_with_required_env() -> None:
    rows = _patch_rows()
    inserts = [row for row in rows if isinstance(row, dict) and "insert" in row]
    assert inserts, "template must insert plugin rows"
    plugins = {}
    for block in inserts:
        for row in block["insert"]:
            plugins[row["id"]] = row
    l1 = plugins["gov-pre-execute"]["config"]["env"]
    for key in ("GOV_POLICY_JSON", "GOV_EXEC_AUDIT_PATH", "GOV_MAX_TOOL_CALLS", "GOV_MAX_DENIES", "GOV_ABORT_MODE"):
        assert key in l1, f"L1 missing env {key}"
    l2 = plugins["gov-approval"]["config"]["env"]
    for key in ("GOV_APPROVAL_POLICY_JSON", "GOV_APPROVAL_AUDIT_PATH", "GOV_APPROVAL_TIMEOUT_MS"):
        assert key in l2, f"L2 missing env {key}"
    # 审批超时必须 ≤ 2s：seam 无内建超时（E136），answerer 挂住会拖死整轮
    assert int(l2["GOV_APPROVAL_TIMEOUT_MS"]) <= 2000


def test_template_declares_read_only_sandbox_and_ask_approval() -> None:
    text = (SANDBOX / "cordis.sandbox.patch.yml").read_text(encoding="utf-8")
    assert "defaultMode: read-only" in text
    # patch 不含 CLI 参数，但文档必须写明启动用 ask
    readme = (SANDBOX / "README.md").read_text(encoding="utf-8")
    assert "approval" in readme.lower() and "ask" in readme


def test_checklist_covers_eight_groups_with_commands() -> None:
    text = (SANDBOX / "target-host-checklist.md").read_text(encoding="utf-8")
    for marker in (
        "unshare -Urm",
        "landlock",
        "bwrap",
        "/dev/kvm",
        "egress",
        "cgroup",
        "TasksMax",
        "NoNewPrivileges",
        "startup_guard.py",
    ):
        assert marker in text, f"checklist missing {marker}"
    # 八个一级小节：## 1..## 8
    for i in range(1, 9):
        assert f"## {i}." in text, f"checklist missing section {i}"


def test_readme_states_unverified_boundary() -> None:
    text = (SANDBOX / "README.md").read_text(encoding="utf-8")
    assert "未验证" in text
    assert "E142" in text
    # 必须点明 L1 出网声明只是参数级启发式，不等于网络隔离
    assert "不是网络隔离" in text
