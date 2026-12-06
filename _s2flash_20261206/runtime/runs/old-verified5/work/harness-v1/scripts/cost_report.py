#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""成本报告 CLI（T31）。

    python harness-v1/scripts/cost_report.py \
        --trajectory harness-v1/runs/fault_injection \
        --models harness-v1/api/models.yaml \
        --budgets harness-v1/obs/budgets.yaml

可选 `--ledger <db>`：把轨迹按租户入账后打印每个租户的快照与预算状态。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from obs.cost import (  # noqa: E402
    BudgetLedger,
    BudgetLimits,
    aggregate,
    charge_from_trajectory,
    format_report,
    load_model_costs,
    read_trajectory_dir,
)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="成本归因与预算余量报告")
    ap.add_argument("--trajectory", required=True, help="trajectory.jsonl 文件或目录")
    ap.add_argument("--models", default=str(ROOT / "api" / "models.yaml"))
    ap.add_argument("--budgets", default=str(ROOT / "obs" / "budgets.yaml"))
    ap.add_argument("--ledger", default="", help="可选：入账到的 SQLite 路径")
    ap.add_argument("--out", default="", help="可选：写 markdown 报告")
    ap.add_argument("--json", action="store_true", help="stdout 输出 JSON")
    args = ap.parse_args(argv)

    records = read_trajectory_dir(args.trajectory)
    costs = load_model_costs(args.models)
    report = aggregate(records, costs)
    limits = BudgetLimits.from_path(args.budgets) if args.budgets else BudgetLimits.empty()
    report["limits"] = {
        "source": limits.source,
        "calibrated": limits.calibrated,
        "limited": limits.limited,
        "defaults": {
            "daily_tokens": limits.defaults.daily_tokens,
            "daily_cost": limits.defaults.daily_cost,
            "warn_at": limits.defaults.warn_at,
        },
    }

    if args.ledger:
        ledger = BudgetLedger(args.ledger, limits)
        try:
            counts = charge_from_trajectory(ledger, records, costs)
            report["ledger"] = {
                "path": str(Path(args.ledger)),
                "charged": counts,
                "tenants": {
                    tenant: ledger.check(tenant)
                    for tenant in sorted(report["by_tenant"].keys())
                },
            }
        finally:
            ledger.close()

    markdown = format_report(report)
    if args.ledger:
        blocks = ["", "## 预算状态", "", "| tenant | tokens | 上限 | 比例 | 状态 |", "|---|---:|---:|---:|---|"]
        for tenant, snap in report["ledger"]["tenants"].items():
            lim = snap["limit"]["daily_tokens"]
            blocks.append(
                f"| {tenant} | {snap['tokens']} | {lim if lim else '不限'} | "
                f"{round(snap['ratio'] * 100, 1)}% | {snap['status']} |"
            )
        markdown += "\n".join(blocks) + "\n"

    if args.out:
        Path(args.out).write_text(markdown, encoding="utf-8")
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(markdown)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
