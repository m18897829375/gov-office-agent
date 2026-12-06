#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""臂 A：M1 内置 YamlPolicyEngine（进程内基线）。"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Mapping

RAIZ = Path(__file__).resolve().parents[3]          # harness-v1/
sys.path.insert(0, str(RAIZ / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import Arm  # noqa: E402

from gov_harness.models import (  # noqa: E402
    Clearance,
    NetworkDecl,
    Protocol_,
    SideEffect,
    Subject,
    ToolSpec,
)
from gov_harness.policy import YamlPolicyEngine  # noqa: E402

POLICY = RAIZ / "policy" / "policy.yaml"


class BuiltinArm(Arm):
    name = "builtin"
    kind = "inproc"

    def __init__(self) -> None:
        self.engine = YamlPolicyEngine.from_path(POLICY)

    def decide_pdp(self, req: Mapping[str, Any]) -> tuple[str, str]:
        s = req["subject"]
        t = req["tool"]
        subject = Subject(
            user_id=s["user_id"],
            roles=frozenset(s["roles"]),
            clearance=Clearance(s["clearance"]),
            tenant_id=s.get("tenant_id", ""),
        )
        side = SideEffect(t["side_effect"])
        spec = ToolSpec(
            name=t["name"],
            version="1.0.0",
            schema={},
            side_effect=side,
            idempotency_key=None if side is SideEffect.NONE else "{task_id}:{step}",
            network=NetworkDecl(declared=True, domains=("lab.local",)),
            max_clearance=Clearance.SECRET,
            timeout_ms=5000,
            result_budget_chars=4096,
            protocol=Protocol_.BUILTIN,
        )
        d = self.engine.decide(subject, spec, {})
        return d.verdict.value, d.matched_rule

    def version(self) -> str:
        return f"gov_harness {getattr(__import__('gov_harness'), '__version__', '?')}"

    def fingerprint(self) -> str:
        return self.engine.fingerprint
