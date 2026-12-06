# -*- coding: utf-8 -*-
"""`policy/compile_rego.py` 的编译确定性与语义映射测试。"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest
import yaml

HARNESS_ROOT = Path(__file__).resolve().parents[1]
POLICY = HARNESS_ROOT / "policy" / "policy.yaml"
COMPILE_DIR = HARNESS_ROOT / "policy"
if str(COMPILE_DIR) not in sys.path:
    sys.path.insert(0, str(COMPILE_DIR))

import compile_rego  # noqa: E402
from gov_harness.policy import PolicyError  # noqa: E402


def _doc() -> dict:
    return yaml.safe_load(POLICY.read_text(encoding="utf-8"))


def test_compile_is_byte_deterministic() -> None:
    first, first_meta = compile_rego.compile_policy(_doc())
    second, second_meta = compile_rego.compile_policy(_doc())
    assert first == second
    assert first_meta == second_meta


def test_write_outputs_are_stable(tmp_path: Path) -> None:
    rego_path = tmp_path / "opa.rego"
    meta_path = tmp_path / "opa.meta.json"
    compile_rego.write_outputs(rego_path, meta_path, policy_path=POLICY)
    before = (rego_path.read_bytes(), meta_path.read_bytes())
    compile_rego.write_outputs(rego_path, meta_path, policy_path=POLICY)
    after = (rego_path.read_bytes(), meta_path.read_bytes())
    assert before == after


def test_rule_order_preserved_and_names_present() -> None:
    rego, meta = compile_rego.compile_policy(_doc())
    names = [r["name"] for r in meta["rules"]]
    assert names == [
        "deny-secret-any",
        "allow-read-doc",
        "allow-search-docs",
        "approve-write-record",
        "approve-export-report",
        # D2：业务 MCP 面 6 条（严格追加在既有 5 条之后；首匹配语义下不改既有裁决）
        "allow-biz-read-context",
        "allow-biz-draft-validate",
        "allow-biz-task-status",
        "allow-biz-draft-write",
        "allow-biz-draft-submit",
        "allow-biz-revision-revise",
    ]
    positions = [rego.index(f'"{name}"') for name in names]
    assert positions == sorted(positions), "Rego 中规则顺序必须与 YAML 一致"
    assert "decision := r0 if {" in rego
    assert "} else := r1 if {" in rego
    assert "} else := r_default" in rego


def test_enum_members_are_compiled_to_values() -> None:
    rego, _ = compile_rego.compile_policy(_doc())
    assert '"secret"' in rego
    assert '"none"' in rego and '"write"' in rego and '"external"' in rego
    assert "Clearance." not in rego
    assert "SideEffect." not in rego


def test_literal_tool_is_equality_and_wildcard_is_unconditional() -> None:
    rego, _ = compile_rego.compile_policy(_doc())
    assert 'input.tool.name == "lab.read_doc"' in rego
    # 红线规则的 tool 是 "*"，不应生成任何工具条件
    secret_block = rego.split("decision := r0 if {", 1)[1].split("}", 1)[0]
    assert "input.tool.name" not in secret_block


def test_glob_tool_becomes_regex() -> None:
    doc = {
        "version": 1,
        "name": "glob-test",
        "autonomy_default": "approve_writes",
        "egress": {"allowlist": ["lab.local"]},
        "rules": [
            {"name": "allow-lab-star", "tool": "lab.*", "roles": ["clerk"], "verdict": "allow"},
            {"name": "allow-q?", "tool": "x.y?z", "verdict": "deny"},
        ],
        "defaults": {"verdict": "deny"},
    }
    rego, _ = compile_rego.compile_policy(doc)
    assert r'regex.match("^lab\\..*$", input.tool.name)' in rego
    assert r'regex.match("^x\\.y.z$", input.tool.name)' in rego


def test_unsupported_glob_is_rejected_at_compile_time() -> None:
    doc = _doc()
    doc["rules"][1]["tool"] = "lab.[abc]"
    with pytest.raises(PolicyError) as excinfo:
        compile_rego.compile_policy(doc)
    assert "unsupported glob" in str(excinfo.value)


def test_duplicate_rule_names_rejected() -> None:
    doc = _doc()
    doc["rules"].append(dict(doc["rules"][1]))
    with pytest.raises(PolicyError) as excinfo:
        compile_rego.compile_policy(doc)
    assert "duplicate rule name" in str(excinfo.value)


def test_meta_carries_egress_autonomy_and_fingerprint() -> None:
    rego, meta = compile_rego.compile_policy(_doc(), source="policy.yaml")
    assert meta["egress_allowlist"] == ["lab.local"]
    assert meta["autonomy_default"] == "approve_writes"
    assert meta["source"] == "policy.yaml"
    assert meta["defaults"]["verdict"] == "deny"
    assert meta["rego_sha256"] == hashlib.sha256(rego.encode("utf-8")).hexdigest()


def test_check_mode_detects_stale_outputs(tmp_path: Path) -> None:
    rego_path = tmp_path / "opa.rego"
    meta_path = tmp_path / "opa.meta.json"
    compile_rego.write_outputs(rego_path, meta_path, policy_path=POLICY)
    assert compile_rego.main(["--policy", str(POLICY), "--rego", str(rego_path), "--meta", str(meta_path), "--check"]) == 0
    rego_path.write_text(rego_path.read_text(encoding="utf-8") + "\n# tampered\n", encoding="utf-8")
    assert compile_rego.main(["--policy", str(POLICY), "--rego", str(rego_path), "--meta", str(meta_path), "--check"]) == 1


def test_committed_rego_matches_source() -> None:
    """仓库里的 opa.rego 必须与当前 policy.yaml 一致（防止忘记重编译）。"""
    assert compile_rego.main(["--check"]) == 0


def test_empty_rules_fall_back_to_default() -> None:
    doc = {
        "version": 1,
        "name": "empty",
        "autonomy_default": "approve_writes",
        "egress": {"allowlist": []},
        "rules": [],
        "defaults": {"verdict": "deny", "reason": "no_rules"},
    }
    rego, meta = compile_rego.compile_policy(doc)
    assert "decision := r_default" in rego
    assert meta["rules"] == []
    assert json.loads(rego.split("r_default := ", 1)[1].splitlines()[0])["reason"] == "no_rules"
