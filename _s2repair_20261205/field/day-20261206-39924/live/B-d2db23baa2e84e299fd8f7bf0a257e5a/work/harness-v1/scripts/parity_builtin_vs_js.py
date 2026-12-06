#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Python 内置引擎 ↔ JS 插件判定 的一致性回归。

用途：DSH 的 `tools/pre-execute` 插件（Node）与 M1 网关（Python）必须对同一策略、
同一请求给出**完全相同的 verdict 与 rule**，否则同一次工具调用在两层的结论会分叉。

覆盖：
- `experiments/e-authz/cases.json` 的 80 条需求用例（固定期望，含 wrapper 层）；
- 随机生成 N 条组合（默认 500，固定 seed）：角色子集 × 密级 × 工具 × 属性。

限制（如实记录）：Python `ToolSpec` 要求 `namespace.tool` 形式的名字，因此一致性
只在带点号的工具上比较；DSH 原生工具（read/write/pwsh）由插件侧的 `tools:` 元数据
覆盖，其策略语义由插件单测与 E2E 用例单独验证。

用法：
    python scripts/parity_builtin_vs_js.py --random 500 --seed 20261123
"""

from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping

HARNESS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HARNESS / "src"))

from gov_harness.models import (  # noqa: E402
    Clearance,
    NetworkDecl,
    Protocol_,
    SideEffect,
    Subject,
    ToolSpec,
)
from gov_harness.policy import YamlPolicyEngine  # noqa: E402

CLI = HARNESS / "plugins" / "gov-pre-execute" / "cli.js"
ROLES = ("clerk", "reviewer", "admin", "guest")
CLEARANCES = ("public", "internal", "sensitive", "secret")
EGRESS = ("lab.local",)


def build_spec(name: str, side_effect: str, protocol: str, clearance: str) -> ToolSpec:
    side = SideEffect(side_effect)
    return ToolSpec(
        name=name,
        version="1.0.0",
        schema={},
        side_effect=side,
        idempotency_key=None if side is SideEffect.NONE else "{task_id}:{step}",
        network=NetworkDecl(declared=True, domains=EGRESS),
        max_clearance=Clearance(clearance),
        timeout_ms=5000,
        result_budget_chars=4096,
        protocol=Protocol_(protocol),
    )


def python_decide(
    engine: YamlPolicyEngine, req: Mapping[str, Any], tools: Mapping[str, Any]
) -> tuple[str, str]:
    tool = str(req["tool"])
    meta = tools.get(tool) or {
        "side_effect": "external",
        "max_clearance": "public",
        "protocol": "native",
    }
    side_effect = str(req.get("side_effect") or meta["side_effect"])
    spec = build_spec(tool, side_effect, str(meta["protocol"]), str(meta["max_clearance"]))
    subject = Subject(
        user_id=str(req["subject"].get("user_id", "")),
        roles=frozenset(str(r) for r in req["subject"].get("roles") or []),
        clearance=Clearance(str(req["subject"]["clearance"])),
        tenant_id=str(req["subject"].get("tenant_id", "")),
    )
    decision = engine.decide(subject, spec, {})
    return decision.verdict.value, decision.matched_rule


def js_decide(requests: list[dict[str, Any]], policy_json: Path, node: str) -> list[dict[str, Any]]:
    payload = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in requests)
    proc = subprocess.run(
        [node, str(CLI), "--policy", str(policy_json)],
        input=payload.encode("utf-8"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"node CLI failed ({proc.returncode}): {proc.stderr.decode('utf-8', 'replace')}")
    out = []
    for line in proc.stdout.decode("utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        if "error" in item:
            raise RuntimeError(f"node CLI error: {item['error']}")
        out.append(item)
    if len(out) != len(requests):
        raise RuntimeError(f"node CLI returned {len(out)} results for {len(requests)} requests")
    return out


def cases_requests(cases: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for case in cases:
        out.append(
            {
                "id": case.get("id"),
                "subject": {
                    "roles": list(case["subject"].get("roles") or []),
                    "clearance": case["subject"]["clearance"],
                    "tenant_id": case["subject"].get("tenant_id", ""),
                    "user_id": case["subject"].get("user_id", ""),
                },
                "tool": case["tool"]["name"],
                "side_effect": case["tool"].get("side_effect"),
                # wrapper 层用例的 expect.verdict 含 egress 终态；PDP 层只比 pdp_verdict
                "expect": case.get("expect", {}).get("pdp_verdict")
                or case.get("expect", {}).get("verdict"),
            }
        )
    return out


def random_requests(
    tools: Mapping[str, Mapping[str, Any]], count: int, seed: int
) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    names = [name for name in sorted(tools) if "." in name]
    names += ["lab.unknown_alpha", "lab.unknown_beta"]
    out = []
    for i in range(count):
        taken = [r for r in ROLES if rng.random() < 0.45]
        out.append(
            {
                "id": f"r{i:04d}",
                "subject": {
                    "roles": taken,
                    "clearance": rng.choice(CLEARANCES),
                    "tenant_id": rng.choice(["t1", "t2", ""]),
                    "user_id": f"u{i}",
                },
                "tool": rng.choice(names),
                "side_effect": None,
                "expect": None,
            }
        )
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="builtin(Python) vs plugin(JS) parity")
    ap.add_argument("--cases", default=str(HARNESS / "experiments" / "e-authz" / "cases.json"))
    ap.add_argument("--policy", default=str(HARNESS / "policy" / "policy.yaml"))
    ap.add_argument("--tools", default=str(HARNESS / "policy" / "tools.yaml"))
    ap.add_argument("--policy-json", default=str(HARNESS / "policy" / "policy.rules.json"))
    ap.add_argument("--random", type=int, default=500)
    ap.add_argument("--seed", type=int, default=20261123)
    ap.add_argument("--node", default="node")
    ap.add_argument("--out", default=str(HARNESS / "runs" / "parity" / "parity-js.json"))
    args = ap.parse_args(argv)

    engine = YamlPolicyEngine.from_path(args.policy)
    import yaml

    tools_doc = yaml.safe_load(Path(args.tools).read_text(encoding="utf-8"))
    tools = dict(tools_doc.get("tools") or {})
    tools["unknown_tool"] = dict(tools_doc.get("unknown_tool") or {})

    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))["cases"]
    fixed = cases_requests(cases)
    randoms = random_requests(tools, args.random, args.seed)
    requests = fixed + randoms

    js = js_decide(requests, Path(args.policy_json), args.node)

    mismatches = []
    agree = 0
    for req, js_item in zip(requests, js):
        py_verdict, py_rule = python_decide(engine, req, tools)
        if py_verdict == js_item["verdict"] and py_rule == js_item["rule"]:
            agree += 1
        else:
            mismatches.append(
                {
                    "id": req["id"],
                    "subject": req["subject"],
                    "tool": req["tool"],
                    "side_effect": req["side_effect"],
                    "python": {"verdict": py_verdict, "rule": py_rule},
                    "js": {"verdict": js_item["verdict"], "rule": js_item["rule"]},
                }
            )

    # 固定用例的期望值也要独立核对（防止两侧同时错）
    expect_bad = [
        {"id": req["id"], "expect": req["expect"], "js": item["verdict"]}
        for req, item in zip(fixed, js)
        if req.get("expect") and req["expect"] != item["verdict"]
    ]

    summary = {
        "policy": args.policy,
        "policy_json": args.policy_json,
        "engine_fingerprint": engine.fingerprint,
        "fixed_cases": len(fixed),
        "random_cases": len(randoms),
        "total": len(requests),
        "agree": agree,
        "mismatches": mismatches,
        "expectation_mismatches": expect_bad,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "total": summary["total"],
                "agree": agree,
                "mismatches": len(mismatches),
                "expectation_mismatches": len(expect_bad),
                "out": str(out),
            },
            ensure_ascii=False,
        )
    )
    return 0 if not mismatches and not expect_bad else 1


if __name__ == "__main__":
    sys.exit(main())
