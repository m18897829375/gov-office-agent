"""T36：L1 出网声明强制的编译层与契约层测试。

三层：
  1. `compile_json` 对 network/domains 的校验与**确定性**；
  2. 真实 `policy.rules.json` 里每个工具都有 network（否则 L1 会 EGRESS_UNDECLARED）；
  3. 所有被插件测试引用的 fixture 也都有 network（防止"改了编译就悄悄 deny 全部"）。
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
import yaml

HARNESS = Path(__file__).resolve().parents[1]


def _compile_module():
    spec = importlib.util.spec_from_file_location(
        "compile_json_for_test", HARNESS / "policy" / "compile_json.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


COMPILE = _compile_module()


def test_compile_is_deterministic_with_network_fields(tmp_path: Path) -> None:
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    COMPILE.compile_files(
        HARNESS / "policy" / "policy.yaml", HARNESS / "policy" / "tools.yaml", a
    )
    COMPILE.compile_files(
        HARNESS / "policy" / "policy.yaml", HARNESS / "policy" / "tools.yaml", b
    )
    assert a.read_bytes() == b.read_bytes()


def test_every_real_tool_declares_network() -> None:
    doc = json.loads((HARNESS / "policy" / "policy.rules.json").read_text(encoding="utf-8"))
    assert doc["tools"], "tools must not be empty"
    for name, meta in doc["tools"].items():
        assert "network" in meta, f"{name} missing network"
        assert meta["network"] in {"none", "allowlist"}, f"{name} bad network {meta['network']}"
        assert isinstance(meta["domains"], list)
        if meta["network"] == "none":
            assert meta["domains"] == [], f"{name}: network=none must not carry domains"
        else:
            assert meta["domains"], f"{name}: network=allowlist needs domains"
    assert doc["unknown_tool"]["network"] in {"none", "allowlist"}


def test_compiled_egress_allowlist_matches_policy() -> None:
    policy = yaml.safe_load((HARNESS / "policy" / "policy.yaml").read_text(encoding="utf-8"))
    doc = json.loads((HARNESS / "policy" / "policy.rules.json").read_text(encoding="utf-8"))
    expected = sorted({str(d) for d in (policy.get("egress") or {}).get("allowlist") or []})
    assert doc["egress"]["allowlist"] == expected


@pytest.mark.parametrize(
    "tool_block, expect",
    [
        ({"side_effect": "none", "protocol": "native", "network": "internet"}, "invalid network"),
        ({"side_effect": "none", "protocol": "native", "network": "allowlist"}, "domains"),
        (
            {"side_effect": "none", "protocol": "native", "network": "none", "domains": ["x"]},
            "must not declare domains",
        ),
    ],
)
def test_compile_rejects_bad_network(tool_block, expect) -> None:
    with pytest.raises(COMPILE.CompileError) as exc:
        COMPILE.normalize_tool("t", tool_block)
    assert expect in str(exc.value)


def test_missing_network_stays_null_not_defaulted() -> None:
    meta = COMPILE.normalize_tool("t", {"side_effect": "none", "protocol": "native"})
    assert meta["network"] is None
    assert meta["domains"] == []


def test_allowlist_domains_are_normalized_and_sorted() -> None:
    meta = COMPILE.normalize_tool(
        "t",
        {
            "side_effect": "none",
            "protocol": "native",
            "network": "allowlist",
            "domains": ["  B.example.com ", "a.example.com", "A.example.com"],
        },
    )
    assert meta["domains"] == ["a.example.com", "b.example.com"]


def test_fixtures_used_by_plugins_declare_network() -> None:
    """插件测试挂载的 e2e/lab 策略也必须有 network，否则 T36 会 deny 全部。"""
    fixtures = [
        HARNESS / "spike" / "m2-pre-execute" / "policy" / "e2e-policy.rules.json",
        HARNESS / "spike" / "m2-approval" / "policy" / "e2e-policy.rules.json",
        HARNESS / "spike" / "m2-closed" / "policy" / "lab.rules.json",
    ]
    for path in fixtures:
        doc = json.loads(path.read_text(encoding="utf-8"))
        for name, meta in doc["tools"].items():
            assert "network" in meta, f"{path.name}: {name} missing network"
            assert meta["network"] in {"none", "allowlist"}
        assert "network" in doc["unknown_tool"], f"{path.name}: unknown_tool missing network"
