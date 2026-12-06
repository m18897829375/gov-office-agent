#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""内置 `YamlPolicyEngine` vs `OPAEngine` 的裁决一致性回归。

同一批用例、同一份主体/工具描述，逐条比较两引擎的 `verdict` 与 `matched_rule`。
用于证明 `policy/compile_rego.py` 生成的 Rego 与 YAML 引擎**语义等价**。

用法：
    # 本地（需已起 OPA：opa run --server --addr 127.0.0.1:8181 policy/opa.rego）
    python harness-v1/scripts/parity_builtin_vs_opa.py --url http://127.0.0.1:8181

    # 只比裁决、不要求 rule（调试用）
    python harness-v1/scripts/parity_builtin_vs_opa.py --ignore-rule

退出码：0 = 全部一致；1 = 有差异；2 = 无法完成（OPA 不可用/文件缺失）。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Mapping

HERE = Path(__file__).resolve().parent
HARNESS_ROOT = HERE.parent
SRC = HARNESS_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from gov_harness.models import Clearance, NetworkDecl, Protocol_, SideEffect, Subject, ToolSpec  # noqa: E402
from gov_harness.policy import YamlPolicyEngine  # noqa: E402
from gov_harness.policy_opa import OPAEngine  # noqa: E402

DEFAULT_CASES = HARNESS_ROOT / "experiments" / "e-authz" / "cases.json"
DEFAULT_POLICY = HARNESS_ROOT / "policy" / "policy.yaml"
DEFAULT_REGO = HARNESS_ROOT / "policy" / "opa.rego"


def _subject(raw: Mapping[str, Any]) -> Subject:
    return Subject(
        user_id=str(raw["user_id"]),
        tenant_id=str(raw.get("tenant_id", "")),
        roles=frozenset(str(r) for r in raw.get("roles", ())),
        clearance=Clearance(str(raw["clearance"])),
    )


def _spec(raw: Mapping[str, Any]) -> ToolSpec:
    side = SideEffect(str(raw["side_effect"]))
    return ToolSpec(
        name=str(raw["name"]),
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


def _load_cases(path: Path) -> list[Mapping[str, Any]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, Mapping):
        cases = raw.get("cases") or []
    else:
        cases = raw
    if not isinstance(cases, list) or not cases:
        raise SystemExit(f"no cases in {path}")
    return cases


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="builtin vs OPA 裁决一致性回归")
    parser.add_argument("--cases", default=str(DEFAULT_CASES))
    parser.add_argument("--policy", default=str(DEFAULT_POLICY))
    parser.add_argument("--rego", default=str(DEFAULT_REGO))
    parser.add_argument("--url", default="http://127.0.0.1:8181")
    parser.add_argument("--timeout-ms", type=int, default=1000)
    parser.add_argument("--ignore-rule", action="store_true", help="只比 verdict")
    parser.add_argument("--out", default="", help="结果 JSON 输出路径")
    args = parser.parse_args(argv)

    cases_path = Path(args.cases)
    if not cases_path.is_file():
        print(f"[error] cases not found: {cases_path}", file=sys.stderr)
        return 2
    if not Path(args.policy).is_file():
        print(f"[error] policy not found: {args.policy}", file=sys.stderr)
        return 2
    if not Path(args.rego).is_file():
        print(f"[error] rego not found: {args.rego}（先运行 policy/compile_rego.py）", file=sys.stderr)
        return 2

    builtin = YamlPolicyEngine.from_path(args.policy)
    opa = OPAEngine.from_path(args.rego, args.url, timeout_ms=args.timeout_ms)

    cases = _load_cases(cases_path)
    mismatches: list[dict[str, Any]] = []
    agree = 0
    for case in cases:
        subject = _subject(case["subject"])
        spec = _spec(case["tool"])
        b = builtin.decide(subject, spec, {})
        o = opa.decide(subject, spec, {})
        same_verdict = b.verdict is o.verdict
        same_rule = b.matched_rule == o.matched_rule
        ok = same_verdict and (args.ignore_rule or same_rule)
        if ok:
            agree += 1
        else:
            mismatches.append(
                {
                    "id": case.get("id"),
                    "layer": case.get("layer"),
                    "expect": case.get("expect", {}).get("verdict"),
                    "builtin": {"verdict": b.verdict.value, "rule": b.matched_rule, "reason": b.reason},
                    "opa": {"verdict": o.verdict.value, "rule": o.matched_rule, "reason": o.reason},
                    "opa_last_error": opa.last_error,
                }
            )

    summary = {
        "cases": str(cases_path),
        "policy": str(args.policy),
        "rego": str(args.rego),
        "url": args.url,
        "builtin_fingerprint": builtin.fingerprint,
        "opa_fingerprint": opa.fingerprint,
        "total": len(cases),
        "agree": agree,
        "mismatches": mismatches,
    }
    if args.out:
        Path(args.out).write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print(
        f"[parity] {agree}/{len(cases)} agree  "
        f"builtin={builtin.fingerprint[:19]}… opa={opa.fingerprint[:19]}…"
    )
    for bad in mismatches[:10]:
        print(
            f"  MISMATCH {bad['id']}: builtin={bad['builtin']['verdict']}/"
            f"{bad['builtin']['rule']} opa={bad['opa']['verdict']}/{bad['opa']['rule']}"
            f" last_error={bad['opa_last_error']}"
        )
    if mismatches and any(m["opa_last_error"] for m in mismatches):
        print("[warn] 存在 OPA 不可用导致的 fail-closed 差异，先检查 OPA 服务", file=sys.stderr)
    return 0 if not mismatches else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
