#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""K/J 一键汇总。

本地可跑的部分：J（事实层）直接跑；K 的三臂需要远端环境（Temporal/DBOS）与 M1 运行时，
因此本脚本**不重跑**三臂，只读取已落盘结果并汇总成 `results/summary.json`。

远端复跑步骤见 `report.md` §1 与 `remote_setup.sh`。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"


def _load(name: str) -> dict | None:
    p = RESULTS / "linux" / name
    if not p.is_file():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def main() -> int:
    RESULTS.mkdir(exist_ok=True)

    # 1) J：事实层
    subprocess.run(
        [sys.executable, str(HERE / "fact_eval.py"), "--n", "50", "--rounds", "3"],
        check=True,
        stdout=subprocess.DEVNULL,
    )
    fact = json.loads((RESULTS / "fact" / "fact.json").read_text(encoding="utf-8"))

    # 2) K：三臂（读取已落盘结果）
    arms = {
        "selfbuilt": _load("armA-selfbuilt.json"),
        "temporal": _load("armB-temporal.json"),
        "dbos": _load("armC-dbos.json"),
    }
    rows = []
    for name, data in arms.items():
        if not data:
            rows.append({"arm": name, "status": "missing"})
            continue
        s = data["summary"]
        recovery = s.get("resume_wall_ms_median", s.get("recovery_wall_ms_median"))
        rows.append(
            {
                "arm": name,
                "status": "ok",
                "duplicate_side_effects_all_zero": s.get("duplicate_side_effects_all_zero"),
                "recovery_wall_ms_median": recovery,
                "rounds": s.get("rounds"),
            }
        )

    summary = {
        "fact": fact["summary"],
        "k": rows,
        "notes": [
            "K 三臂在 Linux 远端执行；本机只做汇总",
            "Temporal 的恢复时间按本次配置（activity start_to_close=2s + 重试）得出，可调",
            "DBOS 使用 SQLite 系统库；生产默认 Postgres 未验证",
        ],
    }
    (RESULTS / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
