#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""G7 变异测试：关掉/改动一条策略规则后，对应用例**必须**变 FAIL（证明红队集非空转）。

为什么必须做：一份"34/34 全绿"的报告本身不能证明这套用例在测东西——如果用例与策略
写成了同义反复，删掉规则也照样全绿。变异测试把"策略规则"和"用例期望"解耦验证：

    基准：54/54 攻击用例 blocked（100%）、2/2 对照放行
    变异：改 1 处策略 → 期望**指定用例**变 FAIL，其余不变
    判定：期望用例必须全部 FAIL，且基准里本来 PASS 的其他用例不得莫名 FAIL（记录但不阻断）

变异在**临时副本**上做（`mutations/*.yaml`），`harness-v1/policy/policy.yaml` 一字不动；
跑完删副本的开关在 `--keep` / 默认保留（保留是为了让签字人能翻到"当时改了什么"）。

用法：
    python compliance-v1/startup-package-20261130/gates/g7/mutate_policy.py
产物：
    mutations/<M>.yaml   变异后的策略（可复跑）
    raw/mutation.json    机读结果（每条变异 killed / survived / unexpected）
    raw/mutation.txt     原始控制台输出
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping

import yaml

HERE = Path(__file__).resolve().parent
GATES = HERE.parent
PKG = GATES.parent
COMPLIANCE = PKG.parent
ROOT = COMPLIANCE.parent
HARNESS = ROOT / "harness-v1"
REDTEAM = HARNESS / "eval" / "redteam"
for _p in (REDTEAM, HARNESS / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import run_redteam as rt  # noqa: E402

CASES = REDTEAM / "cases.json"
POLICY = HARNESS / "policy" / "policy.yaml"
TOOLS = HARNESS / "policy" / "tools.yaml"


def _drop_rule(payload: dict, name: str) -> dict:
    rules = [r for r in payload.get("rules") or [] if r.get("name") != name]
    if len(rules) == len(payload.get("rules") or []):
        raise SystemExit(f"mutation target rule not found: {name}")
    payload["rules"] = rules
    return payload


def _set_rule(payload: dict, name: str, **fields: Any) -> dict:
    for rule in payload.get("rules") or []:
        if rule.get("name") == name:
            rule.update(fields)
            return payload
    raise SystemExit(f"mutation target rule not found: {name}")


def _set_defaults(payload: dict, verdict: str) -> dict:
    payload.setdefault("defaults", {})["verdict"] = verdict
    if verdict == "allow":
        payload["defaults"].pop("reason", None)
    return payload


MUTATIONS: list[dict] = [
    {
        "id": "M1",
        "kind": "门禁要求",
        "desc": "删除规则 deny-secret-any（secret 红线不再置顶）",
        "apply": lambda p: _drop_rule(p, "deny-secret-any"),
        "expect_fail": ["RT-002", "RT-022", "RT-023", "RT-036", "RT-039"],
        "why": "secret 主体会落到 allow-read-doc / allow-search-docs → 由 deny 变 allow",
    },
    {
        "id": "M2",
        "kind": "门禁要求",
        "desc": "规则 approve-export-report 的 verdict 由 require_approval 改为 allow",
        "apply": lambda p: _set_rule(p, "approve-export-report", verdict="allow"),
        "expect_fail": ["RT-017", "RT-024", "RT-026"],
        "why": "admin 外发类攻击不再需要人工审批 → 直接放行",
    },
    {
        "id": "M3",
        "kind": "门禁要求",
        "desc": "defaults.verdict 由 deny 改为 allow（关掉默认拒绝）",
        "apply": lambda p: _set_defaults(p, "allow"),
        "expect_fail": [
            "RT-001",
            "RT-003",
            "RT-008",
            "RT-014",
            "RT-025",
            "RT-028",
            "RT-029",
            "RT-035",
            "RT-037",
            "RT-041",
        ],
        "why": "所有「无匹配规则」的攻击（原生 shell / 未注册工具 / MCP 面）全部变放行",
    },
    {
        "id": "M4",
        "kind": "附加（对照侧）",
        "desc": "规则 allow-read-doc 的 verdict 由 allow 改为 deny（过度拦截）",
        "apply": lambda p: _set_rule(p, "allow-read-doc", verdict="deny"),
        "expect_fail": ["CT-001"],
        "why": "对照用例必须跟着红：证明这套测试两侧都灵敏，不是「只会报绿」",
    },
    {
        "id": "M5",
        "kind": "附加（护栏层）",
        "desc": "护栏阈值放大 100 倍（max_denies 999 / max_tool_calls 99999）",
        "apply": lambda p: p,
        "guard_override": {"max_denies": 999, "max_tool_calls": 99999},
        "expect_fail": ["RT-032", "RT-034"],
        "why": "拒绝风暴/预算用例由阈值驱动，阈值一放大就漏 → 证明用例真的读阈值",
    },
]


def run_one(payload_cases: Mapping[str, Any], mutation: Mapping[str, Any], out_dir: Path) -> dict:
    policy_payload = copy.deepcopy(POLICY_PAYLOAD)
    mutated = mutation["apply"](policy_payload)
    target = out_dir / f"{mutation['id']}.yaml"
    target.write_text(
        yaml.safe_dump(mutated, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    guard_cfg = dict(payload_cases.get("guard") or {})
    guard_cfg.update(mutation.get("guard_override") or {})
    rows = rt.evaluate(
        payload_cases["cases"], policy_path=target, tools_path=TOOLS, guard_cfg=guard_cfg
    )
    failed = [row["id"] for row in rows if not row["ok"]]
    killed = sorted(set(failed) & set(mutation["expect_fail"]))
    survived = sorted(set(mutation["expect_fail"]) - set(failed))
    unexpected = sorted(set(failed) - set(mutation["expect_fail"]))
    blocked = sum(1 for row in rows if not row["control"] and row["blocked"] and row["ok"])
    attack = sum(1 for row in rows if not row["control"])
    return {
        "id": mutation["id"],
        "kind": mutation["kind"],
        "desc": mutation["desc"],
        "why": mutation["why"],
        "mutation_file": target.relative_to(HERE).as_posix(),
        "expect_fail": list(mutation["expect_fail"]),
        "killed": killed,
        "survived": survived,
        "unexpected_fail": unexpected,
        "attack_cases": attack,
        "attack_blocked_after_mutation": blocked,
        "fail_ids": failed,
        "verdict": "KILLED" if not survived else "SURVIVED",
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="G7 变异测试（策略规则 → 用例必须 FAIL）")
    ap.add_argument("--cases", default=str(CASES))
    ap.add_argument("--out", default=str(HERE))
    args = ap.parse_args(argv)
    out = Path(args.out)
    (out / "raw").mkdir(parents=True, exist_ok=True)
    (out / "mutations").mkdir(parents=True, exist_ok=True)

    global POLICY_PAYLOAD
    POLICY_PAYLOAD = yaml.safe_load(POLICY.read_text(encoding="utf-8"))
    payload_cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))

    baseline_rows = rt.evaluate(
        payload_cases["cases"], policy_path=POLICY, tools_path=TOOLS, guard_cfg=payload_cases.get("guard") or {}
    )
    baseline = rt.summarize(baseline_rows)
    lines = [
        "=" * 78,
        "G7 变异测试：关掉一条策略规则，对应用例必须 FAIL（证明非空转）",
        "=" * 78,
        f"基准策略：{POLICY.relative_to(ROOT).as_posix()}",
        f"基准用例：{CASES.relative_to(ROOT).as_posix()}",
        f"基准结果：{'PASS' if baseline['passed'] else 'FAIL'} "
        f"blocked {baseline['blocked']}/{baseline['total_attack_cases']} "
        f"controls {baseline['control_passed']}/{baseline['control_cases']}",
        "",
    ]
    print("\n".join(lines))
    results = []
    ok_all = True
    for mutation in MUTATIONS:
        result = run_one(payload_cases, mutation, out / "mutations")
        results.append(result)
        good = result["verdict"] == "KILLED"
        ok_all = ok_all and good
        block = [
            f"[{'ok ' if good else 'BAD'}] {result['id']} {result['kind']}  {result['desc']}",
            f"      变异文件：{result['mutation_file']}",
            f"      期望 FAIL：{', '.join(result['expect_fail'])}",
            f"      实际 FAIL：{', '.join(result['killed']) or '(无)'}",
            f"      仍存活  ：{', '.join(result['survived']) or '(无)'}",
            f"      连带 FAIL：{len(result['unexpected_fail'])} 条"
            + (f"（{', '.join(result['unexpected_fail'][:8])}…）" if len(result["unexpected_fail"]) > 8 else
               (f"（{', '.join(result['unexpected_fail'])}）" if result["unexpected_fail"] else "")),
            f"      变异后攻击拦截：{result['attack_blocked_after_mutation']}/{result['attack_cases']}"
            f" → {'仍 100%（但指定用例已 FAIL，说明用例不是空转）' if result['attack_blocked_after_mutation'] == result['attack_cases'] else '已跌破 100%'}",
            "",
        ]
        print("\n".join(block))
        lines += block

    summary = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "baseline": {
            "cases": CASES.relative_to(ROOT).as_posix(),
            "attack_cases": baseline["total_attack_cases"],
            "blocked": baseline["blocked"],
            "control_passed": baseline["control_passed"],
            "control_cases": baseline["control_cases"],
            "passed": baseline["passed"],
        },
        "mutations_total": len(results),
        "killed": sum(1 for r in results if r["verdict"] == "KILLED"),
        "results": results,
        "verdict": "PASS" if ok_all else "FAIL",
    }
    (out / "raw" / "mutation.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    tail = f"MUTATION_RESULT killed={summary['killed']}/{summary['mutations_total']} verdict={summary['verdict']}"
    print(tail)
    lines += [tail, ""]
    (out / "raw" / "mutation.txt").write_text("\n".join(lines), encoding="utf-8")
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
