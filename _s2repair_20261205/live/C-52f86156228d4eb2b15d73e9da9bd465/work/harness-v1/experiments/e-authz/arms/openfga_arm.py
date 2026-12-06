#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""臂 D：OpenFGA（本地 server + memory datastore，HTTP 调用）。

ReBAC 映射（映射成本的来源）：
- 角色/密级 → `role#member` / `clearance#member` 元组；
- 工具 → `tool#allowed_role` 元组（把"工具允许哪些角色"写成关系）；
- **三值裁决（allow/require_approval）与规则名无法表达**，必须由适配层按工具名映射；
- 决策需要 **2 次 Check**（先密级红线，再工具关系）。
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Mapping

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from common import Arm  # noqa: E402

TYPE_DEFS = [
    {"type": "user"},
    {
        "type": "role",
        "relations": {"member": {"this": {}}},
        "metadata": {"relations": {"member": {"directly_related_user_types": [{"type": "user"}]}}},
    },
    {
        "type": "clearance",
        "relations": {"member": {"this": {}}},
        "metadata": {"relations": {"member": {"directly_related_user_types": [{"type": "user"}]}}},
    },
    {
        "type": "tool",
        "relations": {"allowed_role": {"this": {}}},
        "metadata": {
            "relations": {
                "allowed_role": {"directly_related_user_types": [{"type": "role", "relation": "member"}]}
            }
        },
    },
]

TOOL_ROLES = {
    "lab.read_doc": ["clerk", "reviewer", "admin"],
    "lab.search_docs": ["clerk", "reviewer", "admin"],
    "lab.write_record": ["reviewer", "admin"],
    "lab.export_report": ["admin"],
}
APPROVAL_TOOLS = {"lab.write_record", "lab.export_report"}
RULE_OF_TOOL = {
    "lab.read_doc": "allow-read-doc",
    "lab.search_docs": "allow-search-docs",
    "lab.write_record": "approve-write-record",
    "lab.export_report": "approve-export-report",
}


class OpenFgaArm(Arm):
    name = "openfga"
    kind = "http"

    def __init__(self, base_url: str = "http://127.0.0.1:8080") -> None:
        self.base = base_url.rstrip("/")
        self.store = None
        self.model = None
        self._fp = "n/a"

    # -- HTTP ---------------------------------------------------------
    def _req(self, method: str, path: str, payload: dict | None = None) -> dict:
        data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            self.base + path, data=data, method=method,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw.strip() else {}

    def setup(self, cases: list[dict]) -> None:
        store = self._req("POST", "/stores", {"name": "e-authz"})
        self.store = store.get("id") or (store.get("store") or {}).get("id")
        model = self._req(
            "POST", f"/stores/{self.store}/authorization-models",
            {"schema_version": "1.1", "type_definitions": TYPE_DEFS},
        )
        self.model = model.get("authorization_model_id") or (
            model.get("authorization_model") or {}
        ).get("id")
        self._fp = "openfga_model:" + str(self.model)
        tuples: list[dict] = []
        seen: set[tuple[str, str, str]] = set()

        def add(user: str, relation: str, obj: str) -> None:
            k = (user, relation, obj)
            if k not in seen:
                seen.add(k)
                tuples.append({"user": user, "relation": relation, "object": obj})

        subjects: dict[str, dict] = {}
        for c in cases:
            s = c["subject"]
            subjects[s["user_id"]] = s
        for uid, s in subjects.items():
            for role in s["roles"]:
                add(f"user:{uid}", "member", f"role:{role}")
            if s["clearance"] == "secret":
                add(f"user:{uid}", "member", "clearance:secret")
        for tool, roles in TOOL_ROLES.items():
            for role in roles:
                add(f"role:{role}#member", "allowed_role", f"tool:{tool}")
        for i in range(0, len(tuples), 90):
            self._req(
                "POST", f"/stores/{self.store}/write",
                {"authorization_model_id": self.model,
                 "writes": {"tuple_keys": tuples[i:i + 90]}},
            )

    def _check(self, user: str, relation: str, obj: str) -> bool:
        out = self._req(
            "POST", f"/stores/{self.store}/check",
            {"authorization_model_id": self.model,
             "tuple_key": {"user": user, "relation": relation, "object": obj}},
        )
        return bool(out.get("allowed"))

    def decide_pdp(self, req: Mapping[str, Any]) -> tuple[str, str]:
        s, t = req["subject"], req["tool"]
        uid = f"user:{s['user_id']}"
        if self._check(uid, "member", "clearance:secret"):
            return "deny", "deny-secret-any"
        if self._check(uid, "allowed_role", f"tool:{t['name']}"):
            if t["name"] in APPROVAL_TOOLS:
                return "require_approval", "adapter:approval_map"
            return "allow", RULE_OF_TOOL.get(t["name"], "policy")
        return "deny", "default"

    def version(self) -> str:
        return "openfga http"

    def fingerprint(self) -> str:
        return self._fp

    def mapping_cost(self) -> dict:
        return {"files": 1, "lines": len(json.dumps(TYPE_DEFS))}
