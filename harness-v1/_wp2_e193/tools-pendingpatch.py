#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""更新 PENDING.md 的服务日志/后台 job 说明（重启后不变的是任务号）。"""

from pathlib import Path

path = Path(__file__).resolve().parent / "PENDING.md"
text = path.read_text(encoding="utf-8")
text = text.replace(
    "- 日志：`_wp2_e193/server.log`",
    "- 日志：`_wp2_e193/console.out.log`（stdout）/ `_wp2_e193/console.err.log`（stderr）",
)
text = text.replace(
    "- 后台 job：`pwsh-64a71abcbc404c75`（`python scripts/web_server.py --port 18301 --engine fixture`）",
    "- 后台 job：`pwsh-bfff589378224d73`（`python scripts/web_server.py --port 18301 --engine fixture`）",
)
note = (
    "\n> 2026-11-30 18:43 已用**去 eval-v1 依赖**的新代码重启过一次；`demo-run/` 未清空，"
    "3 条任务号与审批单号不变（重启后已复验：队列 3 条、clerk 裁决 403）。\n"
)
if "去 eval-v1 依赖" not in text:
    text = text.rstrip() + "\n" + note
path.write_text(text, encoding="utf-8")
print("[pending] updated")
