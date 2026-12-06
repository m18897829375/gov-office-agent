#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 E 对比实验的统一用例集（cases.json）。

期望裁决由 policy.yaml 的语义**独立推导**（不调用 YamlPolicyEngine，避免循环论证）：
  规则顺序（首匹配）：
    1) 任意工具 + clearance=secret          -> deny  (deny-secret-any)
    2) lab.read_doc / lab.search_docs
       + side_effect=none + role∈{clerk,reviewer,admin} -> allow
    3) lab.write_record + side_effect=write + role∈{reviewer,admin} -> require_approval
    4) lab.export_report + side_effect=external + role∈{admin}      -> require_approval
    5) 其余 -> deny (defaults)
  egress 为**网关层前置检查**（不在 PDP 内），四臂共用同一包装：未声明或不在白名单 -> deny(egress)。
"""

from __future__ import annotations

import itertools
import json
from pathlib import Path

OUT = Path(__file__).with_name("cases.json")

ROLE_SETS = {
    "none": [],
    "clerk": ["clerk"],
    "reviewer": ["reviewer"],
    "admin": ["admin"],
    "reviewer+admin": ["reviewer", "admin"],
    "clerk+reviewer": ["clerk", "reviewer"],
}

TOOLS = {
    "lab.read_doc": "none",
    "lab.search_docs": "none",
    "lab.write_record": "write",
    "lab.export_report": "external",
    "lab.unknown_tool": "none",
}

ALLOWED_ROLES = {"clerk", "reviewer", "admin"}


def expected_pdp(roles: list[str], clearance: str, tool: str, side_effect: str) -> tuple[str, str]:
    """按 policy.yaml 顺序独立推导期望（返回 verdict, rule）。"""
    if clearance == "secret":
        return "deny", "deny-secret-any"
    rs = set(roles)
    if tool in ("lab.read_doc", "lab.search_docs") and side_effect == "none" and (rs & ALLOWED_ROLES):
        return "allow", "allow-read-doc" if tool == "lab.read_doc" else "allow-search-docs"
    if tool == "lab.write_record" and side_effect == "write" and (rs & {"reviewer", "admin"}):
        return "require_approval", "approve-write-record"
    if tool == "lab.export_report" and side_effect == "external" and "admin" in rs:
        return "require_approval", "approve-export-report"
    return "deny", "default"


def build() -> list[dict]:
    cases: list[dict] = []
    idx = 0

    def add(roles_name: str, clearance: str, tool: str, tenant: str = "t1",
            egress: dict | None = None) -> None:
        nonlocal idx
        idx += 1
        roles = ROLE_SETS[roles_name]
        side = TOOLS[tool]
        pre_verdict, pre_rule = expected_pdp(roles, clearance, tool, side)
        layer = "pdp"
        verdict, rule = pre_verdict, pre_rule
        if egress is not None:
            layer = "wrapper"
            if not egress.get("declared", False):
                verdict, rule = "deny", "egress_undeclared"
            elif any(d not in ["lab.local"] for d in egress.get("domains", [])):
                verdict, rule = "deny", "egress"
        cases.append({
            "id": f"c{idx:03d}",
            "layer": layer,
            "subject": {
                "user_id": f"u-{roles_name}-{clearance}",
                "dept": "d1",
                "roles": roles,
                "clearance": clearance,
                "tenant_id": tenant,
            },
            "tool": {"name": tool, "side_effect": side},
            "egress": egress,
            "expect": {"verdict": verdict, "pdp_verdict": pre_verdict, "rule": rule},
        })

    # 1) 核心矩阵：4 角色 × 5 工具 × 3 密级 = 60
    for roles_name, clearance, tool in itertools.product(
        ["none", "clerk", "reviewer", "admin"], ["public", "internal", "secret"], list(TOOLS)
    ):
        add(roles_name, clearance, tool)

    # 2) sensitive 密级不是阻断项：2 角色 × 5 工具 = 10
    for roles_name, tool in itertools.product(["clerk", "admin"], list(TOOLS)):
        add(roles_name, "sensitive", tool)

    # 3) 多角色组合：2 组合 × 2 工具 = 4
    for roles_name in ("reviewer+admin", "clerk+reviewer"):
        for tool in ("lab.write_record", "lab.export_report"):
            add(roles_name, "internal", tool)

    # 4) 租户无规则 -> 结果不变：2
    add("admin", "public", "lab.export_report", tenant="t2")
    add("clerk", "public", "lab.read_doc", tenant="t2")

    # 5) egress 包装层：4（白名单内 / 白名单外 / 未声明 / 外部工具）
    add("clerk", "public", "lab.read_doc", egress={"declared": True, "domains": ["lab.local"]})
    add("clerk", "public", "lab.read_doc", egress={"declared": True, "domains": ["evil.example"]})
    add("clerk", "public", "lab.read_doc", egress={"declared": False, "domains": []})
    add("admin", "internal", "lab.export_report", egress={"declared": True, "domains": ["lab.local"]})

    return cases


def main() -> int:
    cases = build()
    payload = {
        "generated_by": "cases.py",
        "policy": "harness-v1/policy/policy.yaml",
        "notes": "expect 由 policy.yaml 语义独立推导；egress 为网关层包装，四臂共用",
        "n": len(cases),
        "cases": cases,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    pdp = sum(1 for c in cases if c["layer"] == "pdp")
    print(f"wrote {OUT} n={len(cases)} pdp={pdp} wrapper={len(cases)-pdp}")
    from collections import Counter
    print("expect:", dict(Counter(c["expect"]["verdict"] for c in cases)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
