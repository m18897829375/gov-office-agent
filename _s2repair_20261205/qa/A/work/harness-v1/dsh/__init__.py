"""D3：DSH（DeepSeek Harness）headless 驱动 + 隔离 home/profile 的 Python 侧工具。

- `run_task`：**唯一**的 DSH 启动入口（子进程 + `--json` 事件流 + session JSONL 回填）；
- `setup_home`：幂等地把 `plugins/@gov/*` 复制进 `dsh/dsh-home`，并从仓库
  `policy/policy.rules.json` 派生 DSH 侧策略（MCP 工具名带 `mcp__business__` 前缀）。

本包不 import `scenarios/**`，避免循环依赖；`scenarios/dsh_generator.py` 反向依赖本包。
"""

from __future__ import annotations

__all__ = ["run_task", "setup_home"]
