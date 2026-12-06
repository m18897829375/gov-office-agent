#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""臂 B：OPA（Rego + 本地 server，HTTP 调用）。

Rego 用 `else` 链模拟 policy.yaml 的"首匹配优先"，default 兜底 deny。
"""

from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path
from typing import Any, Mapping

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from common import Arm  # noqa: E402

REG0 = """package gov

import future.keywords.if
import future.keywords.in

deny_secret := {"verdict": "deny", "rule": "deny-secret-any"}
allow_read := {"verdict": "allow", "rule": "allow-read-doc"}
allow_search := {"verdict": "allow", "rule": "allow-search-docs"}
approve_write := {"verdict": "require_approval", "rule": "approve-write-record"}
approve_export := {"verdict": "require_approval", "rule": "approve-export-report"}
deny_default := {"verdict": "deny", "rule": "default"}

decision := deny_secret if {
	input.subject.clearance == "secret"
} else := allow_read if {
	input.tool.name == "lab.read_doc"
	input.tool.side_effect == "none"
	overlap(input.subject.roles, ["clerk", "reviewer", "admin"])
} else := allow_search if {
	input.tool.name == "lab.search_docs"
	input.tool.side_effect == "none"
	overlap(input.subject.roles, ["clerk", "reviewer", "admin"])
} else := approve_write if {
	input.tool.name == "lab.write_record"
	input.tool.side_effect == "write"
	overlap(input.subject.roles, ["reviewer", "admin"])
} else := approve_export if {
	input.tool.name == "lab.export_report"
	input.tool.side_effect == "external"
	overlap(input.subject.roles, ["admin"])
} else := deny_default

overlap(a, b) if {
	some x in a
	some y in b
	x == y
}
"""


class OpaArm(Arm):
    name = "opa"
    kind = "http"

    def __init__(self, base_url: str = "http://127.0.0.1:8181") -> None:
        self.base = base_url.rstrip("/")
        self._fp = "n/a"

    @staticmethod
    def write_policy(dst: Path) -> Path:
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(REG0, encoding="utf-8")
        return dst

    def set_fingerprint(self, fp: str) -> None:
        self._fp = fp

    def _post(self, path: str, payload: dict) -> dict:
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def decide_pdp(self, req: Mapping[str, Any]) -> tuple[str, str]:
        out = self._post("/v1/data/gov/decision", {"input": req})
        result = out.get("result") or {}
        if not result:
            return "deny", "undefined"
        return str(result.get("verdict", "deny")), str(result.get("rule", "unknown"))

    def version(self) -> str:
        try:
            with urllib.request.urlopen(self.base + "/health", timeout=5) as r:
                return "opa http " + str(r.status)
        except Exception:
            return "opa"

    def fingerprint(self) -> str:
        return self._fp

    def mapping_cost(self) -> dict:
        return {"files": 1, "lines": len(REG0.splitlines())}
