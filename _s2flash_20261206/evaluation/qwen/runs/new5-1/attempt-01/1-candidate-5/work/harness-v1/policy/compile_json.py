#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 policy.yaml + tools.yaml 编译成 DSH 插件可读的 policy.rules.json。

为什么需要它：DSH 的 `tools/pre-execute` 插件（Node）拿不到 Python 的 `ToolSpec`，
只拿得到工具名与参数。策略规则又需要"工具属性"（side_effect / 密级）才能求值，
所以把策略与工具元数据编译成一份确定性 JSON，插件与 Python 引擎共享同一事实源。

确定性要求：同一输入两次编译必须**字节相同**（键排序、规则保持 YAML 顺序、
集合类字段排序、紧凑但可 diff 的 2 空格缩进、结尾换行）。

语义等价要求：本脚本产出的 `rules` 必须与 `YamlPolicyEngine` 的
「有序首匹配 + 默认拒绝」逐字段等价（parity 由
`scripts/parity_builtin_vs_js.py` 在 80 条固定用例 + 500 条随机组合上验证）。

用法：
    python policy/compile_json.py
    python policy/compile_json.py --policy x.yaml --tools x.tools.yaml --out x.rules.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Mapping

import yaml

HERE = Path(__file__).resolve().parent
DEFAULT_POLICY = HERE / "policy.yaml"
DEFAULT_TOOLS = HERE / "tools.yaml"
DEFAULT_OUT = HERE / "policy.rules.json"

VALID_VERDICTS = {"allow", "deny", "require_approval"}
VALID_SIDE_EFFECTS = {"none", "write", "external"}
VALID_CLEARANCES = {"public", "internal", "sensitive", "secret"}
VALID_PROTOCOLS = {"mcp", "skill", "plugin", "builtin", "native"}
# T36：出网声明。缺失 = 未声明（插件侧 deny EGRESS_UNDECLARED，fail-closed），
# 不使用默认值——"没写"与"写了 none"在语义上必须可区分。
VALID_NETWORKS = {"none", "allowlist"}
ALLOWED_RULE_KEYS = {
    "name",
    "tool",
    "roles",
    "tenants",
    "side_effect",
    "clearances",
    "verdict",
    "required_role",
    "reason",
}


class CompileError(ValueError):
    pass


def _canonical_json(obj: Any) -> str:
    """与 gov_harness.models.canonical_json 完全一致的稳定序列化。"""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _content_digest(obj: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical_json(obj).encode("utf-8")).hexdigest()


def _as_list(value: Any, field: str, rule_name: str) -> list[Any] | None:
    if value is None:
        return None
    if isinstance(value, (str, bytes)):
        return [value]
    if isinstance(value, (list, tuple)):
        return list(value)
    raise CompileError(f"rule {rule_name!r}: {field} must be a string or list")


def _check_enum(items: list[str], allowed: set[str], field: str, rule_name: str) -> list[str]:
    bad = [item for item in items if item not in allowed]
    if bad:
        raise CompileError(f"rule {rule_name!r}: invalid {field} values {bad}")
    return items


def load_policy(path: Path) -> Mapping[str, Any]:
    if not path.is_file():
        raise CompileError(f"policy file not found: {path}")
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(doc, Mapping):
        raise CompileError("policy file must contain a mapping at top level")
    return doc


def load_tools(path: Path) -> Mapping[str, Any]:
    if not path.is_file():
        raise CompileError(f"tools file not found: {path}")
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(doc, Mapping):
        raise CompileError("tools file must contain a mapping at top level")
    return doc


def normalize_tool(name: str, raw: Any) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise CompileError(f"tool {name!r}: declaration must be a mapping")
    side_effect = str(raw.get("side_effect", "external"))
    if side_effect not in VALID_SIDE_EFFECTS:
        raise CompileError(f"tool {name!r}: invalid side_effect {side_effect!r}")
    clearance = str(raw.get("max_clearance", "public"))
    if clearance not in VALID_CLEARANCES:
        raise CompileError(f"tool {name!r}: invalid max_clearance {clearance!r}")
    protocol = str(raw.get("protocol", "native"))
    if protocol not in VALID_PROTOCOLS:
        raise CompileError(f"tool {name!r}: invalid protocol {protocol!r}")

    # T36：network 必须显式声明；缺失保留 None（编译产物里是 null），
    # 由插件判 EGRESS_UNDECLARED —— 不在编译期补默认值，避免"没写=none"的静默升级。
    network_raw = raw.get("network", None)
    network: str | None = None
    domains: list[str] = []
    if network_raw is not None:
        network = str(network_raw)
        if network not in VALID_NETWORKS:
            raise CompileError(f"tool {name!r}: invalid network {network!r}")
        raw_domains = raw.get("domains") or []
        if not isinstance(raw_domains, (list, tuple)):
            raise CompileError(f"tool {name!r}: domains must be a list")
        domains = sorted({str(d).strip().lower() for d in raw_domains if str(d).strip()})
        if network == "allowlist" and not domains:
            raise CompileError(f"tool {name!r}: network=allowlist requires non-empty domains")
        if network == "none" and domains:
            raise CompileError(f"tool {name!r}: network=none must not declare domains")

    return {
        "side_effect": side_effect,
        "max_clearance": clearance,
        "protocol": protocol,
        "network": network,
        "domains": domains,
    }


def normalize_rules(raw_rules: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_rules, (list, tuple)):
        raise CompileError("rules must be a list")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i, raw in enumerate(raw_rules):
        if not isinstance(raw, Mapping):
            raise CompileError(f"rules[{i}] must be a mapping")
        unknown = set(raw) - ALLOWED_RULE_KEYS
        if unknown:
            raise CompileError(f"rules[{i}] has unknown keys: {sorted(unknown)}")
        name = str(raw.get("name") or f"rule-{i}")
        if name in seen:
            raise CompileError(f"duplicate rule name: {name!r} (rules[{i}])")
        seen.add(name)
        verdict = str(raw.get("verdict", "deny"))
        if verdict not in VALID_VERDICTS:
            raise CompileError(f"rule {name!r}: invalid verdict {verdict!r}")

        roles = _as_list(raw.get("roles"), "roles", name)
        tenants = _as_list(raw.get("tenants"), "tenants", name)
        sides = _as_list(raw.get("side_effect"), "side_effect", name)
        clears = _as_list(raw.get("clearances"), "clearances", name)
        if sides is not None:
            sides = _check_enum([str(s) for s in sides], VALID_SIDE_EFFECTS, "side_effect", name)
        if clears is not None:
            clears = _check_enum([str(c) for c in clears], VALID_CLEARANCES, "clearances", name)

        out.append(
            {
                "name": name,
                "tool": str(raw.get("tool", "*")),
                "roles": sorted({str(r) for r in roles}) if roles is not None else None,
                "tenants": sorted({str(t) for t in tenants}) if tenants is not None else None,
                "side_effects": sorted(set(sides)) if sides is not None else None,
                "clearances": sorted(set(clears)) if clears is not None else None,
                "verdict": verdict,
                "required_role": str(raw["required_role"]) if raw.get("required_role") else None,
                "reason": str(raw["reason"]) if raw.get("reason") else None,
            }
        )
    return out


def compile_document(policy: Mapping[str, Any], tools: Mapping[str, Any]) -> dict[str, Any]:
    rules = normalize_rules(policy.get("rules") or [])
    defaults = policy.get("defaults") or {}
    if not isinstance(defaults, Mapping):
        raise CompileError("defaults must be a mapping")
    default_verdict = str(defaults.get("verdict", "deny"))
    if default_verdict not in VALID_VERDICTS:
        raise CompileError(f"defaults.verdict invalid: {default_verdict!r}")

    egress = policy.get("egress") or {}
    if not isinstance(egress, Mapping):
        raise CompileError("egress must be a mapping")
    allow = egress.get("allowlist") or []
    if not isinstance(allow, (list, tuple)):
        raise CompileError("egress.allowlist must be a list")

    raw_tools = tools.get("tools") or {}
    if not isinstance(raw_tools, Mapping):
        raise CompileError("tools must be a mapping")
    tool_map = {str(name): normalize_tool(str(name), spec) for name, spec in raw_tools.items()}
    unknown_tool = normalize_tool("unknown_tool", tools.get("unknown_tool") or {})

    # 与 YamlPolicyEngine 的指纹口径一致：content_digest({"version","name","document"})
    fingerprint = _content_digest(
        {
            "version": policy.get("version"),
            "name": str(policy.get("name") or "unnamed"),
            "document": dict(policy),
        }
    )

    return {
        "schema": 1,
        "compiled_by": "policy/compile_json.py",
        "name": str(policy.get("name") or "unnamed"),
        "version": policy.get("version"),
        "policy_fingerprint": fingerprint,
        "autonomy_default": str(policy.get("autonomy_default", "approve_writes")),
        "egress": {"allowlist": sorted({str(d) for d in allow})},
        "defaults": {
            "verdict": default_verdict,
            "reason": str(defaults.get("reason", "no_matching_rule")),
        },
        "rules": rules,
        "tools": {name: tool_map[name] for name in sorted(tool_map)},
        "unknown_tool": unknown_tool,
    }


def compile_files(policy_path: Path, tools_path: Path, out_path: Path) -> dict[str, Any]:
    policy = load_policy(policy_path)
    tools = load_tools(tools_path)
    doc = compile_document(policy, tools)
    doc["source_sha256"] = "sha256:" + hashlib.sha256(policy_path.read_bytes()).hexdigest()
    doc["tools_sha256"] = "sha256:" + hashlib.sha256(tools_path.read_bytes()).hexdigest()
    text = json.dumps(doc, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")
    return doc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="compile policy.yaml + tools.yaml -> policy.rules.json")
    ap.add_argument("--policy", default=str(DEFAULT_POLICY))
    ap.add_argument("--tools", default=str(DEFAULT_TOOLS))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    args = ap.parse_args(argv)
    doc = compile_files(Path(args.policy), Path(args.tools), Path(args.out))
    print(
        json.dumps(
            {
                "out": args.out,
                "rules": len(doc["rules"]),
                "tools": len(doc["tools"]),
                "policy_fingerprint": doc["policy_fingerprint"],
                "source_sha256": doc["source_sha256"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
