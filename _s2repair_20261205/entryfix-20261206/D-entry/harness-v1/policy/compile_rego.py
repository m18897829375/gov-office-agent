#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 `policy.yaml` 确定性编译成 `opa.rego` + `opa.meta.json`。

设计要点
--------
1. **单一事实源**：手写的只有 `policy.yaml`；Rego 是编译产物，不手改。
2. **语义等价**：Rego 用 `else` 链复刻 `YamlPolicyEngine` 的"有序首匹配 + 默认拒绝"，
   规则顺序按 YAML 原序保留，未命中落到 `defaults`。
3. **确定性**：同一份 YAML 两次编译字节相同（集合成员排序、键序固定、无时间戳）。
4. **可判定失败**：工具名模式只支持 `*` 与 `?`（与 fnmatch 的子集等价）；
   出现 `[`、`]`、`\\` 等未支持语法时**编译期报错**，不生成可能语义漂移的 Rego。

用法
----
    python harness-v1/policy/compile_rego.py                # 写 policy/opa.rego + opa.meta.json
    python harness-v1/policy/compile_rego.py --check        # 只校验产物是否与源一致（CI 用）
    python harness-v1/policy/compile_rego.py --print        # 打到 stdout
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Mapping

HERE = Path(__file__).resolve().parent
HARNESS_ROOT = HERE.parent
SRC = HARNESS_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from gov_harness.policy import PolicyError, Rule, YamlPolicyEngine  # noqa: E402

DEFAULT_REGO = HERE / "opa.rego"
DEFAULT_META = HERE / "opa.meta.json"

# fnmatch 里语义明确、在 Rego/RE2 里等价的两类通配符；其余一律编译期拒绝。
_SUPPORTED_GLOB = {"*", "?"}
_UNSUPPORTED_GLOB_CHARS = set("[]\\")

_HEADER = """\
# 本文件由 harness-v1/policy/compile_rego.py 从 policy.yaml 生成，**不要手改**。
# 源：{source}  policy={name} version={version} rules={n_rules}
# 重编译：python harness-v1/policy/compile_rego.py
package gov

import future.keywords.if
import future.keywords.in
"""


def _rego_string(value: str) -> str:
    """JSON 字符串转义与 Rego 字符串字面量一致（Go 风格转义）。"""
    return json.dumps(value, ensure_ascii=False)


def _tool_condition(pattern: str) -> str | None:
    """把工具名模式编译成 Rego 条件（fnmatch 的受支持子集）；`*` 返回 None 表示无条件。"""
    unsupported = _UNSUPPORTED_GLOB_CHARS & set(pattern)
    if unsupported:
        raise PolicyError(
            f"tool pattern {pattern!r} uses unsupported glob syntax {sorted(unsupported)}; "
            "只支持 '*' 与 '?'（编译期拒绝，避免与 fnmatch 语义漂移）"
        )
    if pattern == "*":
        return None
    if "*" not in pattern and "?" not in pattern:
        return f"input.tool.name == {_rego_string(pattern)}"
    parts: list[str] = ["^"]
    for ch in pattern:
        if ch == "*":
            parts.append(".*")
        elif ch == "?":
            parts.append(".")
        else:
            parts.append(re.escape(ch))
    parts.append("$")
    return f"regex.match({_rego_string(''.join(parts))}, input.tool.name)"


def _scalar(value: Any) -> str:
    """枚举取 .value（str-Enum 的 str() 会给出 'Clearance.SECRET'，不能直接用）。"""
    return str(getattr(value, "value", value))


def _members(values: frozenset[Any] | None) -> list[str] | None:
    if values is None:
        return None
    return sorted(_scalar(v) for v in values)


def _body_for(rule: Rule) -> list[str]:
    """一条规则的全部条件（Rego 表达式），保持与 Rule.matches 的判定顺序一致。"""
    lines: list[str] = []
    tool = _tool_condition(rule.tool)
    if tool is not None:
        lines.append(tool)
    roles = _members(rule.roles)
    if roles is not None:
        lines.append(f"overlap(input.subject.roles, {json.dumps(roles, ensure_ascii=False)})")
    tenants = _members(rule.tenants)
    if tenants is not None:
        lines.append(
            f"input.subject.tenant_id in {json.dumps(tenants, ensure_ascii=False)}"
        )
    effects = _members(rule.side_effects)
    if effects is not None:
        lines.append(f"input.tool.side_effect in {json.dumps(effects, ensure_ascii=False)}")
    clearances = _members(rule.clearances)
    if clearances is not None:
        lines.append(
            f"input.subject.clearance in {json.dumps(clearances, ensure_ascii=False)}"
        )
    return lines


def _rule_object(rule: Rule) -> dict[str, Any]:
    # reason 与内置引擎完全一致：显式 reason 优先，否则 rule:<name>。
    return {
        "verdict": rule.verdict.value,
        "rule": rule.name,
        "reason": rule.reason or f"rule:{rule.name}",
        "required_role": rule.required_role,
    }


def _const_name(index: int) -> str:
    return f"r{index}"


def compile_policy(document: Mapping[str, Any], *, source: str = "policy.yaml") -> tuple[str, dict[str, Any]]:
    """编译一份策略文档，返回 (rego 文本, meta)。纯函数，便于测试。"""
    engine = YamlPolicyEngine(document)
    rules = list(engine._rules)  # noqa: SLF001 - 编译期需要有序规则，端口不暴露
    defaults = document.get("defaults") or {}
    default_verdict = str(defaults.get("verdict", "deny"))
    default_reason = str(defaults.get("reason", "no_matching_rule"))

    out: list[str] = [
        _HEADER.format(
            source=source,
            name=engine._name,  # noqa: SLF001
            version=engine._version,  # noqa: SLF001
            n_rules=len(rules),
        )
    ]
    for i, rule in enumerate(rules):
        obj = _rule_object(rule)
        out.append(f"{_const_name(i)} := {json.dumps(obj, ensure_ascii=False, sort_keys=True)}")
    default_obj = {
        "verdict": default_verdict,
        "rule": "default",
        "reason": default_reason,
        "required_role": None,
    }
    out.append("")
    out.append(f"r_default := {json.dumps(default_obj, ensure_ascii=False, sort_keys=True)}")
    out.append("")

    # 有序首匹配：else 链，未命中落到 r_default。
    chain: list[str] = []
    for i, rule in enumerate(rules):
        body = _body_for(rule) or ["true"]
        head = f"decision := {_const_name(i)} if {{" if i == 0 else f"}} else := {_const_name(i)} if {{"
        chain.append(head)
        for line in body:
            chain.append(f"\t{line}")
    if chain:
        chain.append("} else := r_default")
    else:
        chain.append("decision := r_default")
    out.extend(chain)
    out.extend(
        [
            "",
            "overlap(a, b) if {",
            "\tsome x in a",
            "\tsome y in b",
            "\tx == y",
            "}",
            "",
        ]
    )
    rego = "\n".join(out)

    meta = {
        "source": source,
        "version": engine._version,  # noqa: SLF001
        "name": engine._name,  # noqa: SLF001
        "egress_allowlist": sorted(engine.egress_allowlist),
        "autonomy_default": engine.autonomy_default.value,
        "defaults": {"verdict": default_verdict, "reason": default_reason, "rule": "default"},
        "rules": [
            {
                "name": r.name,
                "tool": r.tool,
                "verdict": r.verdict.value,
                "required_role": r.required_role,
            }
            for r in rules
        ],
        "rego_sha256": hashlib.sha256(rego.encode("utf-8")).hexdigest(),
    }
    return rego, meta


def compile_file(path: str | Path, *, source: str | None = None) -> tuple[str, dict[str, Any]]:
    p = Path(path)
    if not p.is_file():
        raise PolicyError(f"policy file not found: {p}")
    engine = YamlPolicyEngine.from_path(p)
    return compile_policy(
        engine._document,  # noqa: SLF001 - 编译期需要原始文档
        source=source or p.name,
    )


def write_outputs(
    rego_path: str | Path = DEFAULT_REGO,
    meta_path: str | Path = DEFAULT_META,
    *,
    policy_path: str | Path | None = None,
) -> tuple[Path, Path]:
    policy_path = Path(policy_path) if policy_path else HERE / "policy.yaml"
    rego, meta = compile_file(policy_path)
    rego_path = Path(rego_path)
    meta_path = Path(meta_path)
    rego_path.write_text(rego, encoding="utf-8", newline="\n")
    meta_path.write_text(
        json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return rego_path, meta_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="compile policy.yaml -> opa.rego + opa.meta.json")
    parser.add_argument("--policy", default=str(HERE / "policy.yaml"))
    parser.add_argument("--rego", default=str(DEFAULT_REGO))
    parser.add_argument("--meta", default=str(DEFAULT_META))
    parser.add_argument("--check", action="store_true", help="只校验产物与源一致，不写文件")
    parser.add_argument("--print", action="store_true", dest="to_stdout", help="打印 Rego 到 stdout")
    args = parser.parse_args(argv)

    rego, meta = compile_file(args.policy)
    if args.to_stdout:
        print(rego)
        return 0
    if args.check:
        rego_path, meta_path = Path(args.rego), Path(args.meta)
        expected_meta = json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        ok_rego = rego_path.is_file() and rego_path.read_text(encoding="utf-8") == rego
        ok_meta = meta_path.is_file() and meta_path.read_text(encoding="utf-8") == expected_meta
        if ok_rego and ok_meta:
            print(f"[ok] {rego_path.name} / {meta_path.name} 与 {Path(args.policy).name} 一致")
            return 0
        print(
            f"[stale] rego_match={ok_rego} meta_match={ok_meta}；请运行 compile_rego.py 重新生成",
            file=sys.stderr,
        )
        return 1
    rego_path, meta_path = write_outputs(args.rego, args.meta, policy_path=args.policy)
    print(f"[ok] 写入 {rego_path} 与 {meta_path}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
