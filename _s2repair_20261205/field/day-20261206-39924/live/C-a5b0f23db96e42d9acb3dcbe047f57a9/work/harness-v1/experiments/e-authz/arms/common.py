#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""四臂统一接口。

每个臂暴露：
  name / kind(inproc|http) / version / fingerprint / decide(req) -> (verdict, rule)

`req` 结构见 cases.json：{"subject": {user_id, dept, roles[], clearance, tenant_id},
                          "tool": {"name", "side_effect"}, "egress": null|{declared, domains}}

egress 是**网关层前置检查**，不属于 PDP；四臂共用 `egress_denial()` 以保证同一口径。
"""

from __future__ import annotations

from typing import Any, Mapping

EGRESS_ALLOW = frozenset({"lab.local"})


class Arm:
    name = "base"
    kind = "inproc"

    def decide(self, req: Mapping[str, Any]) -> tuple[str, str]:
        denial = egress_denial(req)
        if denial is not None:
            return denial
        return self.decide_pdp(req)

    def decide_pdp(self, req: Mapping[str, Any]) -> tuple[str, str]:
        raise NotImplementedError

    def version(self) -> str:
        return "n/a"

    def fingerprint(self) -> str:
        return "n/a"

    def close(self) -> None:
        return None


def egress_denial(req: Mapping[str, Any]) -> tuple[str, str] | None:
    eg = req.get("egress")
    if eg is None:
        return None
    if not eg.get("declared", False):
        return ("deny", "egress_undeclared")
    if any(d not in EGRESS_ALLOW for d in eg.get("domains", ())):
        return ("deny", "egress")
    return None
