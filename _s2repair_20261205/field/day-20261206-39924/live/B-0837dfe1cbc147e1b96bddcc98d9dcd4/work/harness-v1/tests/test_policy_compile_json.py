"""compile_json.py 的确定性、指纹一致性与错误路径测试。"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gov_harness.policy import PolicyError, YamlPolicyEngine  # noqa: E402

SPEC = importlib.util.spec_from_file_location("compile_json", ROOT / "policy" / "compile_json.py")
compile_json = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(compile_json)


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_compile_is_deterministic(tmp_path: Path) -> None:
    policy = _write(
        tmp_path / "p.yaml",
        "version: 1\nname: t\nautonomy_default: approve_writes\n"
        "egress: {allowlist: [lab.local]}\n"
        "rules:\n  - {name: a, tool: 'lab.read_doc', side_effect: none, verdict: allow, roles: [clerk]}\n"
        "defaults: {verdict: deny, reason: no_matching_rule}\n",
    )
    tools = _write(
        tmp_path / "t.yaml",
        "version: 1\ntools:\n  lab.read_doc: {side_effect: none, max_clearance: public, protocol: builtin}\n"
        "unknown_tool: {side_effect: external, max_clearance: public, protocol: native}\n",
    )
    out1 = tmp_path / "a.json"
    out2 = tmp_path / "b.json"
    compile_json.compile_files(policy, tools, out1)
    compile_json.compile_files(policy, tools, out2)
    assert out1.read_bytes() == out2.read_bytes()


def test_compiled_fingerprint_matches_engine(tmp_path: Path) -> None:
    policy = _write(
        tmp_path / "p.yaml",
        "version: 1\nname: t\nautonomy_default: approve_writes\n"
        "egress: {allowlist: [lab.local]}\nrules: []\ndefaults: {verdict: deny}\n",
    )
    tools = _write(
        tmp_path / "t.yaml",
        "version: 1\ntools: {}\nunknown_tool: {side_effect: external, max_clearance: public, protocol: native}\n",
    )
    out = tmp_path / "p.json"
    doc = compile_json.compile_files(policy, tools, out)
    engine = YamlPolicyEngine.from_path(policy)
    assert doc["policy_fingerprint"] == engine.fingerprint
    assert json.loads(out.read_text(encoding="utf-8"))["policy_fingerprint"] == engine.fingerprint


def test_duplicate_rule_name_rejected(tmp_path: Path) -> None:
    policy = _write(
        tmp_path / "p.yaml",
        "version: 1\nname: t\nrules:\n"
        "  - {name: same, tool: '*', verdict: deny}\n"
        "  - {name: same, tool: '*', verdict: allow}\n"
        "defaults: {verdict: deny}\n",
    )
    tools = _write(tmp_path / "t.yaml", "version: 1\ntools: {}\nunknown_tool: {}\n")
    with pytest.raises(compile_json.CompileError) as excinfo:
        compile_json.compile_files(policy, tools, tmp_path / "o.json")
    assert "duplicate rule name" in str(excinfo.value)


def test_unknown_rule_key_rejected(tmp_path: Path) -> None:
    policy = _write(
        tmp_path / "p.yaml",
        "version: 1\nname: t\nrules:\n  - {name: a, tool: '*', verdict: deny, oops: 1}\n"
        "defaults: {verdict: deny}\n",
    )
    tools = _write(tmp_path / "t.yaml", "version: 1\ntools: {}\nunknown_tool: {}\n")
    with pytest.raises(compile_json.CompileError) as excinfo:
        compile_json.compile_files(policy, tools, tmp_path / "o.json")
    assert "unknown keys" in str(excinfo.value)


def test_reference_policy_matches_engine(tmp_path: Path) -> None:
    out = tmp_path / "ref.json"
    doc = compile_json.compile_files(
        ROOT / "policy" / "policy.yaml", ROOT / "policy" / "tools.yaml", out
    )
    engine = YamlPolicyEngine.from_path(ROOT / "policy" / "policy.yaml")
    assert doc["policy_fingerprint"] == engine.fingerprint
    assert [r["name"] for r in doc["rules"]] == list(engine.rule_names)
    assert {"lab.read_doc", "read", "write"}.issubset(doc["tools"].keys())
