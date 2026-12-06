# 真实工具接入样板（P1-01 / ①）

> 状态：**样板已跑通网关全流水线**；**不是**真实政务系统，也未连接任何政务专网。
> 代码：`tools/adapters/gov_doc_stub.py` ｜ 测试：`tests/test_gov_doc_stub.py`

## 1. 交付边界（先说清楚）

| 是 | 不是 |
|---|---|
| 一个形状真实（12 字段 `ToolSpec` + 幂等键 + verify + compensate）的可替换适配器 | 真实公文系统、真实签章/CA/公文编号 |
| 本地 JSON 持久化的后端替身，进程崩溃后仍可 readback | 政务专网、生产数据库、真实 HTTP 接口 |
| 网关六步管线、幂等重放、verify 回滚、崩溃恢复的**可复跑证据** | 与真实系统的联调/压测/合规验收 |

替换真实接口只需要实现**同一个接口**，不需要改网关/策略/`ToolSpec`：

```python
class GovDocBackend(Protocol):
    def create_doc(self, doc: Mapping[str, Any]) -> dict[str, Any]: ...
    def get_doc(self, doc_id: str) -> dict[str, Any] | None: ...
    def delete_doc(self, doc_id: str) -> int: ...
    def count_docs(self) -> int: ...
```

- 后端替换：把 `JsonFileGovDocSystem` 换成 HTTP/SOAP 客户端（实现上面四个方法）；
- 适配器替换：若真实接口的回执字段不同，只改 `GovDocCreateAdapter.execute/readback`
  的映射，**回执与 readback 必须同形状**（`ReceiptVerifier` 比对内容摘要）；
- 策略替换：`GOV_DOC_POLICY_RULES` 追加到参考策略末尾（首匹配语义下不改变既有裁决）；
- 测试注入键 `_simulate/_fake_success/_wrong_receipt/_crash_after_write` 只在进程内
  适配器保留；真实接口不实现它们（见 §4 下划线参数坑）。

## 2. `ToolSpec` 12 字段（`GOV_DOC_CREATE_SPEC`）

| # | 字段 | 值 | 作用 |
|---|---|---|---|
| 1 | `name` | `gov.doc.create` | 必须 `namespace.tool` |
| 2 | `version` | `1.0.0-stub` | 随适配器升级递增 |
| 3 | `schema` | JSON Schema（`additionalProperties: false`） | 网关 `validate` 第一步；注入键也必须显式声明 |
| 4 | `side_effect` | `write` | 写类：必须带幂等键；执行后必须 verify |
| 5 | `idempotency_key` | `{task_id}:{args.doc_id}` | 同任务同公文只允许一次真实写入 |
| 6 | `network` | `NetworkDecl.no_egress()` | 声明不出网；未声明 → `egress_undeclared` deny |
| 7 | `max_clearance` | `internal` | 主体密级不足 → deny |
| 8 | `timeout_ms` | `3000` | 网关线程超时守卫 |
| 9 | `result_budget_chars` | `2000` | 结果预算（超出截断 + 全量摘要） |
| 10 | `protocol` | `builtin` | M1 进程内适配器；MCP 见 §4 |
| 11 | `verify_spec` | `{"mode":"readback","compare":"content_digest",...}` | 非 None 才启用独立读回复核 |
| 12 | `compensate` | `auto` | verify/执行失败 → 自动撤销；撤销失败 → 死信 + blocked |

撤销工具 `gov.doc.delete` 单独注册 `register_undo("gov.doc.create", "gov.doc.delete")`，
**不暴露给模型**，只由网关补偿路径调用。

## 3. 六步管线（跑通的行为）

```
validate ─ schema / egress / clearance
   ↓
decide   ─ YamlPolicyEngine（首匹配 + 默认拒绝），写类 require_approval
   ↓
claim    ─ claim_idempotency(key, tool, args_digest)
   ↓
execute  ─ GovDocCreateAdapter.execute()（JSON 原子落盘；日志追加）
   ↓
verify   ─ ReceiptVerifier：adapter.readback(args) vs 执行输出，content_digest 比对
   ↓
commit   ─ journal COMMIT + tool_calls=committed + 审计 tool.executed + 幂等 envelope
```

关键不变量：

1. **工具自报成功不算成功**：`_fake_success`（不写却返回成功）被 readback 识破 →
   `verify.failed` + 任务 blocked；
2. **verify 失败必须撤销**：`_wrong_receipt`（真写但回执不一致）→
   `compensation.applied(status=ok)` + 残留被删除 + 无死信；
3. **副作用恰好一次**：同参第二次调用命中幂等 envelope，`dedup_hit=true`、
   适配器**不再执行**；复用 `call_id` 时 `tool_calls` 仍为 1 行；
4. **补偿可执行而不是“记一笔”**：`gov.doc.delete` 真删 JSON 记录并 readback 核对。

## 4. FastMCP 边界与 1.27.0 下划线参数坑（已实测）

现场：`mcp 1.27.0`（SDK 自带 FastMCP）+ `fastmcp 3.2.4`（独立包，本仓未用）。
FastMCP 从 Python 函数签名生成 JSON Schema，**拒绝任何下划线开头的参数名**：

```text
$ python - <<'PY'
from mcp.server.fastmcp.utilities.func_metadata import func_metadata

def tool(x: str, _simulate: str = "none") -> dict:
    return {"ok": True}

try:
    func_metadata(tool)
except Exception as exc:
    print(type(exc).__name__, exc)
PY
InvalidSignature Parameter _simulate of tool cannot start with '_'
```

源码位置：`mcp/server/fastmcp/utilities/func_metadata.py:229-230`（`param.name.startswith("_")`）。
这与 `mcp/business_server.py` 的实测结论一致；后者因此改用低层 `mcp.server.Server`
+ 显式 `inputSchema`（见 `mcp/business_server.py:40-46`）。

对本样板的约束：

- `gov.doc.create` 的 4 个测试注入键**不能**直接做成 FastMCP 工具参数；
- 如果要把该适配器暴露为 MCP 工具，二选一：
  1. **推荐**：MCP 签名只保留业务参数（`doc_id/title/body/issuing_agency/status`），
     注入键仅在进程内实验适配器存在；测试走 `gateway.invoke`，不经 MCP；
  2. 需要 `_dsh` 之类协议参数时，改用低层 `mcp.server.Server` 显式 schema（同
     `business_server.py`），不要用 `@mcp.tool` 装饰带下划线参数的函数。
- **`mcp/` 目录禁止放 `__init__.py`**：顶层 `mcp` 是已安装的 MCP SDK 包名；
  放 `__init__.py` 会让 `import mcp` 解析到本地目录（`mcp/README.md` 已固化为契约）。
  `tools/` 可以放 `__init__.py`，两者互不影响。

## 5. 运行

```powershell
cd harness-v1
$env:PYTHONPATH="src"
python -m pytest tests/test_gov_doc_stub.py -q
python tools/crash_recovery_drill.py --json
```

预期：样板用例全绿；崩溃演练 `duplicate_side_effects=0`、`tool_outcome_unknown_count=1`、
`journal_pending_after_resume=0`、`audit_chain_ok=true`。

## 6. 已知限制

- JSON 文件后端不是并发安全的（单写者 dev 形态）；真实系统由后端事务保证；
- `verify_spec` 目前只有 `mode=readback` 一种语义（`None` = 必须人工核对）；
- 真实系统的鉴权/重试/限流不在样板内，属接入时的新增实现；
- Postgres 切换未兑现，见 `docs/p1-postgres-switch.md`。
