# -*- coding: utf-8 -*-
"""生成 `_wp11_gw/changes.diff`：本任务新增文件 vs 空文件的统一 diff。

说明：P1-01 未修改任何既有文件（只新增），因此没有“旧→新”的 diff；
本脚本用 difflib 把每个新增文件按 `b/<路径>` 输出，便于人工复核新增内容。
"""

from __future__ import annotations

import difflib
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "_wp11_gw" / "changes.diff"

NEW_FILES = [
    "tools/__init__.py",
    "tools/adapters/__init__.py",
    "tools/adapters/gov_doc_stub.py",
    "tools/version_registry.py",
    "tools/versions.json",
    "tools/regression_gate.py",
    "tools/crash_recovery_drill.py",
    "tools/deny_storm_drill.py",
    "tests/test_gov_doc_stub.py",
    "tests/test_version_registry.py",
    "tests/test_regression_gate.py",
    "docs/p1-tool-gateway.md",
    "docs/p1-versioning.md",
    "docs/p1-regression-gate.md",
    "docs/p1-crash-recovery.md",
    "docs/p1-deny-storm.md",
    "docs/p1-postgres-switch.md",
    "P1-01-REPORT.md",
    "_wp11_gw/evidence.md",
    "_wp11_gw/external-changes.json",
    "_wp11_gw/backup/README.md",
    "_wp11_gw/backup/manifest.json",
    "_wp11_gw/scripts/run_all.ps1",
    "_wp11_gw/scripts/backup_baseline.ps1",
    "_wp11_gw/scripts/make_diff.py",
    "_wp11_gw/scripts/probe_fastmcp_underscore.py",
]


def main() -> int:
    chunks = [
        f"# P1-01 changes (generated {datetime.now().isoformat(timespec='seconds')})",
        "# 新增文件 diff（vs /dev/null）。既有文件的唯一改动见 existing-file-diff.patch",
        "# （tests/test_scenario_pipeline.py 快照常量，归因 P1-02 的 gateway 审计字段）。",
        "",
    ]
    missing = []
    for rel in NEW_FILES:
        path = ROOT / rel
        if not path.is_file():
            missing.append(rel)
            continue
        text = path.read_text(encoding="utf-8")
        lines = text.splitlines(keepends=True)
        chunks.extend(
            difflib.unified_diff(
                [],
                lines,
                fromfile="/dev/null",
                tofile=f"b/{rel}",
                n=3,
                lineterm="\n",
            )
        )
        chunks.append("\n")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("".join(chunks), encoding="utf-8")
    print(f"[diff] wrote {OUT} ({OUT.stat().st_size} bytes)")
    if missing:
        print("[diff] WARNING missing: " + ", ".join(missing))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
