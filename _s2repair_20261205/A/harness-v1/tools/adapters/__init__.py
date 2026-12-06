"""工具适配器样板。

- `gov_doc_stub.py`（P1-01）：公文系统写接口样板（网关六步管线/幂等/补偿/崩溃恢复）；
- `gov_system_stub.py`（P1-02）：公文/会议外部系统集成样板。

注意：`mcp/` 目录禁止放 `__init__.py`（顶层 `mcp` 是 MCP SDK 包名）；
`tools/` 放 `__init__.py` 只影响本包，与 MCP SDK 无关。
"""
