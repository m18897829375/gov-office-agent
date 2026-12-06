# -*- coding: utf-8 -*-
"""工具供应链准入（MCP allowlist / 脚本与描述哈希 / 启动前闸门）。"""

from .startup_guard import SupplyViolation, guard, guard_or_raise

__all__ = ["SupplyViolation", "guard", "guard_or_raise"]
