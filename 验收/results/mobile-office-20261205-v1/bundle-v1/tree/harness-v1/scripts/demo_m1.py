#!/usr/bin/env python3
"""M1 演示脚本：五条决策路径 + 崩溃重放。

    python harness-v1/scripts/demo_m1.py                 # 五路径 + replay
    python harness-v1/scripts/demo_m1.py --case replay    # 只跑崩溃重放
    python harness-v1/scripts/demo_m1.py --case egress --out <dir>

产物：<out>/<case>/{state.db,journal.ndjson,audit.jsonl,trajectory.jsonl,world.json}
"""

from __future__ import annotations

import sys
from pathlib import Path

HARNESS = Path(__file__).resolve().parents[1]
SRC = HARNESS / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from gov_harness.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
