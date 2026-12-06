#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""臂 C：Casbin（进程内，PyCasbin 1.43）。

映射说明（也是"映射成本"指标的一部分）：
- Casbin 只有 allow/deny 两种 effect，**表达不了 require_approval**；
  因此策略里写 allow，适配层再按工具把 allow 映射成 require_approval。
- 规则顺序用 `priority` effect 模拟（secret 红线 priority=1）。
- 角色用 `g` 继承；secret 密级用一个虚拟角色 `secret_clearance` 表达。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Mapping

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from common import Arm  # noqa: E402

import casbin  # noqa: E402

GEN = HERE.parent / "env" / "casbin"

MODEL = """[request_definition]
r = sub, obj, act

[policy_definition]
p = priority, sub, obj, act, eft

[role_definition]
g = _, _

[policy_effect]
e = priority(p_eft) || deny

[matchers]
m = (r.sub == p.sub || g(r.sub, p.sub)) && (r.obj == p.obj || p.obj == "*") && (r.act == p.act || p.act == "*")
"""

POLICY_ROWS = [
    ("1", "secret_clearance", "*", "*", "deny"),
    ("10", "clerk", "lab.read_doc", "none", "allow"),
    ("10", "reviewer", "lab.read_doc", "none", "allow"),
    ("10", "admin", "lab.read_doc", "none", "allow"),
    ("10", "clerk", "lab.search_docs", "none", "allow"),
    ("10", "reviewer", "lab.search_docs", "none", "allow"),
    ("10", "admin", "lab.search_docs", "none", "allow"),
    ("20", "reviewer", "lab.write_record", "write", "allow"),
    ("20", "admin", "lab.write_record", "write", "allow"),
    ("20", "admin", "lab.export_report", "external", "allow"),
]

APPROVAL_TOOLS = {"lab.write_record", "lab.export_report"}


class CasbinArm(Arm):
    name = "casbin"
    kind = "inproc"

    def __init__(self) -> None:
        GEN.mkdir(parents=True, exist_ok=True)
        (GEN / "model.conf").write_text(MODEL, encoding="utf-8")
        lines = ["p, " + ", ".join(r) for r in POLICY_ROWS]
        (GEN / "policy.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
        self._engine = casbin.Enforcer(str(GEN / "model.conf"), str(GEN / "policy.csv"))
        self._lines = len(MODEL.splitlines()) + len(lines)

    def _load_subject(self, s: Mapping[str, Any]) -> str:
        uid = s["user_id"]
        for role in s["roles"]:
            if not self._engine.has_grouping_policy(uid, role):
                self._engine.add_grouping_policy(uid, role)
        if s["clearance"] == "secret" and not self._engine.has_grouping_policy(uid, "secret_clearance"):
            self._engine.add_grouping_policy(uid, "secret_clearance")
        return uid

    def decide_pdp(self, req: Mapping[str, Any]) -> tuple[str, str]:
        s, t = req["subject"], req["tool"]
        uid = self._load_subject(s)
        allowed = self._engine.enforce(uid, t["name"], t["side_effect"])
        if not allowed:
            return "deny", "default"
        if t["name"] in APPROVAL_TOOLS:
            return "require_approval", "adapter:approval_map"
        return "allow", "policy"

    def version(self) -> str:
        return f"casbin {getattr(casbin, '__version__', '1.43')}"

    def fingerprint(self) -> str:
        import hashlib
        h = hashlib.sha256()
        h.update(MODEL.encode("utf-8"))
        h.update("\n".join("|".join(r) for r in POLICY_ROWS).encode("utf-8"))
        return "sha256:" + h.hexdigest()

    def mapping_cost(self) -> dict:
        return {"files": 2, "lines": self._lines}
