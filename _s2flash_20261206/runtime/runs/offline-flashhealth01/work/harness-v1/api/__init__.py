"""M6-a 对外 API v0（FastAPI，ASGI 内测试，不启真实端口）。

定位：把 M1 的库函数（`gov_harness.*`）暴露成有契约的 HTTP 接口。
本包**只调用** `gov_harness`，不改其核心；契约以 `08-对外API与多模型适配.md` 为准。
"""

from __future__ import annotations

from .app import create_app

__all__ = ["create_app"]
