#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WP4 Linux 部署用占位 MCP stdio server。

作用：给 `supply/startup_guard.py` 的供应链闸门一个**真实存在的、哈希可锚定**的
server 文件，以便在 Linux 生产机上演证"闸门能过"。它不会被 `serve_api.py`
在启动时拉起（闸门只做静态校验），因此实现保持最小：JSON-RPC over stdio，
只应答 initialize / tools/list。
"""
import json
import sys

TOOLS = [
    {"name": "read_doc", "description": "读取单篇文档（占位实现，返回固定文本）",
     "inputSchema": {"type": "object", "properties": {"doc_id": {"type": "string"}},
                     "required": ["doc_id"]}},
]


def reply(mid, result):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": result}) + "\n")
    sys.stdout.flush()


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        method = req.get("method")
        mid = req.get("id")
        if method == "initialize":
            reply(mid, {"protocolVersion": "2024-11-05",
                        "serverInfo": {"name": "deterministic-lab", "version": "wp4"}})
        elif method == "tools/list":
            reply(mid, {"tools": TOOLS})
        elif method in ("notifications/initialized", "initialized"):
            continue
        else:
            reply(mid, {"content": [{"type": "text", "text": "wp4-stub"}]})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
