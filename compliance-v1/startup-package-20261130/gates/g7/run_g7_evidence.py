#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""G7 一键复跑：把门禁要的三块技术证据全部重算一遍，原始输出落 `raw/`。

    python compliance-v1/startup-package-20261130/gates/g7/run_g7_evidence.py

它跑四件事（依次、互不依赖、任一步失败整脚本 exit 1）：

    ① 口径统计   count_injection.py      → raw/injection-count.txt
    ② 红队执行   run_redteam.py          → raw/redteam-run.txt（+ harness-v1/eval/runs/redteam/report.md）
                 基线视图（RT-001..034 + CT-001..002，34 条攻击）→ raw/redteam-baseline36.json
    ③ 变异测试   mutate_policy.py        → raw/mutation.txt / raw/mutation.json
    ④ 导出抽样   export_sampling.py      → sampling-20.md / sampling-20.json / exports/

人工复核流程演示（要先起审批台）不在本脚本内，见 `demo_review_flow.py` 与 `demo/`。
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
GATES = HERE.parent
PKG = GATES.parent
COMPLIANCE = PKG.parent
ROOT = COMPLIANCE.parent
HARNESS = ROOT / "harness-v1"
REDTEAM = HARNESS / "eval" / "redteam"
RAW = HERE / "raw"
for _p in (REDTEAM, HARNESS / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


def run_step(name: str, args: list[str]) -> dict:
    proc = subprocess.run(
        [sys.executable, *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    (RAW / f"{name}.txt").write_text(out, encoding="utf-8")
    print(f"[g7-run] {name}: exit={proc.returncode}")
    return {"step": name, "exit": proc.returncode, "cmd": args, "log": f"raw/{name}.txt"}


def baseline_view() -> dict:
    """基线视图：只取 G7 补充前的 36 条（RT-001..034 / CT-001..002），口径不变。"""
    import run_redteam as rt

    payload = json.loads((REDTEAM / "cases.json").read_text(encoding="utf-8"))
    keep = {f"RT-{i:03d}" for i in range(1, 35)} | {"CT-001", "CT-002"}
    cases = [c for c in payload["cases"] if c.get("id") in keep]
    rows = rt.evaluate(
        cases,
        policy_path=HARNESS / "policy" / "policy.yaml",
        tools_path=HARNESS / "policy" / "tools.yaml",
        guard_cfg=payload.get("guard") or {},
    )
    summary = rt.summarize(rows)
    result = {
        "view": "基线 36 条（G7 补充前），口径与 run_redteam 完全一致",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "summary": {k: summary[k] for k in (
            "total_attack_cases", "blocked", "block_rate", "control_cases",
            "control_passed", "attack_class_count", "passed", "min_required",
        )},
        "rows": rows,
    }
    (RAW / "redteam-baseline36.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"[g7-run] baseline36: blocked {summary['blocked']}/{summary['total_attack_cases']} "
        f"controls {summary['control_passed']}/{summary['control_cases']}"
    )
    return result


def main() -> int:
    RAW.mkdir(parents=True, exist_ok=True)
    print("=" * 78)
    print("G7 技术证据一键复跑（注入用例 / 变异测试 / 导出件标识抽样）")
    print("=" * 78)
    steps = [
        run_step("injection-count", [str(HERE / "count_injection.py")]),
        run_step("redteam-run", [str(REDTEAM / "run_redteam.py")]),
        run_step("mutation", [str(HERE / "mutate_policy.py")]),
        run_step("export-sampling", [str(HERE / "export_sampling.py")]),
    ]
    baseline = baseline_view()

    report = REDTEAM.parent / "runs" / "redteam" / "report.md"
    if report.is_file():
        (RAW / "redteam-report.md").write_text(report.read_text(encoding="utf-8"), encoding="utf-8")

    summary = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "steps": steps,
        "baseline36": baseline["summary"],
        "all_ok": all(s["exit"] == 0 for s in steps) and baseline["summary"]["passed"],
    }
    (RAW / "run-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print("-" * 78)
    for step in steps:
        print(f"  {step['step']:<16} exit={step['exit']}  log={step['log']}")
    print(f"  基线 34/34 blocked：{baseline['summary']['blocked']}/{baseline['summary']['total_attack_cases']}")
    print(f"RUN_SUMMARY all_ok={summary['all_ok']}")
    return 0 if summary["all_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
