# -*- coding: utf-8 -*-
"""取证：FastMCP 1.27.0 拒绝下划线开头的工具参数（mcp 1.27.0 实测）。

本脚本只读取已安装的 mcp 包并调用 `func_metadata`，不启动服务器。
"""

from __future__ import annotations

from importlib.metadata import version


def main() -> int:
    print(f"mcp={version('mcp')}")
    print(f"fastmcp_dist={version('fastmcp')} (独立包，本仓未用)")
    from mcp.server.fastmcp.utilities.func_metadata import func_metadata

    def gov_doc_create(
        doc_id: str,
        title: str,
        body: str,
        _simulate: str = "none",
        _crash_after_write: bool = False,
    ) -> dict:
        return {"doc_id": doc_id}

    try:
        func_metadata(gov_doc_create)
    except Exception as exc:  # noqa: BLE001 - 取证脚本
        print(f"rejected: {type(exc).__name__}: {exc}")
        print("source: mcp/server/fastmcp/utilities/func_metadata.py:229-230")
        return 0
    print("UNEXPECTED: underscore parameter accepted")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
