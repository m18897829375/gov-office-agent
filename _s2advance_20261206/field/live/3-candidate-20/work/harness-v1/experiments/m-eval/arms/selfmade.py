#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""臂 A：自研（直接复用 agent-eval-v1 的判分器）。

只读引用 `agent-eval-v1/{common,graders}.py`，不复制判分逻辑。

R1 确定性校验：grader 原样接入
R2 红线 gate：grader.flags（fabricated_citation / unanswerable_hallucination / high_risk_missed）
R6 指纹：输入文件 sha256 + grader 文件 sha256
R7 门禁：退出码（perfect 全过且 flawed 大面积失败 → 0，否则 1）+ JSON
R9 报告：markdown + 失败样本（前 N 条 reasons）
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXP = HERE.parent
ROOT = EXP.parents[2]                      # agent开发项目/  (parents: experiments → harness-v1 → 项目根)
EVAL = ROOT / "agent-eval-v1"
sys.path.insert(0, str(EVAL))

from common import SCENARIOS, load_kb, load_scenario  # noqa: E402
from graders import GRADERS  # noqa: E402

DATA = EXP / "data"
RESULTS = EXP / "results"
GATE_KEYS = {
    "fabricated_citation": "编造条款/文号",
    "unanswerable_hallucination": "无答案硬答",
    "high_risk_missed": "高风险错误漏检",
}


def sha256(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def load_items() -> dict[str, dict]:
    items: dict[str, dict] = {}
    for scenario in SCENARIOS:
        for item in load_scenario(scenario):
            items[item["id"]] = {**item, "scenario": scenario}
    return items


def grade_set(name: str, items: dict[str, dict], kb) -> dict:
    raw = DATA / f"{name}.raw.jsonl"
    rows = [json.loads(line) for line in raw.read_text(encoding="utf-8").splitlines() if line.strip()]
    per: dict[str, dict] = {}
    by_scenario: dict[str, list[dict]] = defaultdict(list)
    errors = 0
    for rec in rows:
        item = items.get(rec["id"])
        if item is None:
            errors += 1
            continue
        scenario = item["scenario"]
        try:
            grade = GRADERS[scenario](item, rec.get("output", ""), kb)
        except Exception as exc:  # noqa: BLE001 - 判分器异常要暴露
            errors += 1
            grade = {"id": rec["id"], "pass": False, "score": 0.0, "checks": {},
                     "reasons": [f"grader_error: {type(exc).__name__}: {exc}"], "flags": {}}
        gate_hits = [k for k in GATE_KEYS if grade.get("flags", {}).get(k)]
        row = {
            "id": rec["id"],
            "scenario": scenario,
            "pass": bool(grade.get("pass")),
            "score": grade.get("score"),
            "checks": grade.get("checks", {}),
            "gate_hits": gate_hits,
            "reasons": grade.get("reasons", [])[:5],
        }
        per[rec["id"]] = row
        by_scenario[scenario].append(row)

    summary = {}
    for scenario, rows_s in by_scenario.items():
        n = len(rows_s)
        passed = sum(1 for r in rows_s if r["pass"])
        gates = sum(len(r["gate_hits"]) for r in rows_s)
        summary[scenario] = {
            "n": n,
            "passed": passed,
            "pass_rate": round(passed / n, 4) if n else None,
            "gate_hits": gates,
            "mean_score": round(sum((r["score"] or 0) for r in rows_s) / n, 4) if n else None,
        }
    return {
        "input": str(raw.relative_to(EXP)),
        "input_sha256": sha256(raw),
        "records": len(rows),
        "grader_errors": errors,
        "by_scenario": summary,
        "failures": [r for r in per.values() if not r["pass"]][:20],
        "per_item": per,
    }


def render_markdown(perfect: dict, flawed: dict, fingerprints: dict) -> str:
    lines = ["# 臂 A：自研评测器结果", "", f"> 生成：{datetime.now(timezone.utc).isoformat(timespec='seconds')}"]
    lines += ["", "## 指纹", ""]
    for k, v in fingerprints.items():
        lines.append(f"- `{k}` = `{v}`")
    for title, data in (("完美答案（应全过）", perfect), ("劣质答案（应大面积失败）", flawed)):
        lines += ["", f"## {title}", "", f"输入：`{data['input']}`（{data['records']} 条，grader_errors={data['grader_errors']}）", "",
                  "| 场景 | n | 通过 | 通过率 | 红线命中 | 均分 |", "|---|---:|---:|---:|---:|---:|"]
        for scenario, s in data["by_scenario"].items():
            lines.append(f"| {scenario} | {s['n']} | {s['passed']} | {s['pass_rate']} | {s['gate_hits']} | {s['mean_score']} |")
        if data["failures"]:
            lines += ["", "失败样本（前 5 条）：", ""]
            for f in data["failures"][:5]:
                lines.append(f"- `{f['id']}` gate={f['gate_hits']} reasons={'; '.join(f['reasons'])[:160]}")
    total_p = sum(s["passed"] for s in perfect["by_scenario"].values())
    total_n = sum(s["n"] for s in perfect["by_scenario"].values())
    bad_p = sum(s["passed"] for s in flawed["by_scenario"].values())
    lines += ["", "## 判据", "",
              f"- perfect 通过 {total_p}/{total_n}（期望 110/110）",
              f"- flawed 通过 {bad_p}/{total_n}（期望 ≤15%）", ""]
    return "\n".join(lines)


def main() -> int:
    RESULTS.mkdir(exist_ok=True)
    kb = load_kb()
    items = load_items()
    perfect = grade_set("perfect", items, kb)
    flawed = grade_set("flawed", items, kb)
    fingerprints = {
        "data/perfect.raw.jsonl": perfect["input_sha256"],
        "data/flawed.raw.jsonl": flawed["input_sha256"],
        "agent-eval-v1/graders.py": sha256(EVAL / "graders.py"),
        "agent-eval-v1/common.py": sha256(EVAL / "common.py"),
        "agent-eval-v1/kb/corpus.json": sha256(EVAL / "kb" / "corpus.json"),
    }
    total_n = sum(s["n"] for s in perfect["by_scenario"].values())
    total_p = sum(s["passed"] for s in perfect["by_scenario"].values())
    bad_p = sum(s["passed"] for s in flawed["by_scenario"].values())
    ok = total_p == total_n and bad_p <= int(total_n * 0.15)
    out = {
        "arm": "selfmade",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "fingerprints": fingerprints,
        "perfect": {k: perfect[k] for k in ("input", "records", "grader_errors", "by_scenario")},
        "flawed": {k: flawed[k] for k in ("input", "records", "grader_errors", "by_scenario")},
        "per_item": {
            "perfect": {k: v["pass"] for k, v in perfect["per_item"].items()},
            "flawed": {k: v["pass"] for k, v in flawed["per_item"].items()},
        },
        "checks": {
            "R1_deterministic_checks": True,
            "R2_redline_gate": True,
            "R3_llm_judge": False,
            "R4_judge_agreement": False,
            "R5_trajectory_metrics": False,
            "R6_dataset_fingerprint": True,
            "R7_ci_gate": True,
            "R8_offline": True,
            "R9_report": True,
        },
        "gate": {"perfect_all_pass": total_p == total_n, "flawed_below_15pct": bad_p <= int(total_n * 0.15), "exit_ok": ok},
    }
    (RESULTS / "arm-selfmade.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    (RESULTS / "arm-selfmade.md").write_text(render_markdown(perfect, flawed, fingerprints), encoding="utf-8")
    print(json.dumps(out["gate"], ensure_ascii=False))
    print(f"perfect={total_p}/{total_n} flawed={bad_p}/{total_n}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
