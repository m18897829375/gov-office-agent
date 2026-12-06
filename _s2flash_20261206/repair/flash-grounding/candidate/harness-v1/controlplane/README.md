# controlplane — DSH 工具执行接到 Python 控制面（T42）

## 为什么存在

DSH 的 L1 插件（`plugins/gov-pre-execute`）决定**能不能调用**；它不负责**执行记账**。
本目录让写工具的执行真的走 `gov_harness.Gateway`，于是下面这些在 DSH 路径上真实发生：

- 七步流水线：`validate → decide → claim(幂等) → execute(超时) → verify(receipt) → commit`
- `journal.ndjson`（begin/commit）、`audit.jsonl`（哈希链，含 verify.failed / compensation.applied）
- `trajectory.jsonl`（TrajectoryRecord，16 字段）
- 幂等：同一 `(tool, args)` 第二次调用 `dedup_hit=true`，副作用只发生一次
- 崩溃恢复：执行后、提交前中断，重启后按幂等键读回流并提交（`recovered_by_readback`）
- 补偿：`write_result` 的 undo 工具可把写入回滚

## 路由表（12 个工具与 lab server 同名）

| 工具 | 路由 | 产生控制面记录 |
|---|---|---|
| `read_doc` / `read_doc_chunk` / `search_docs` / `list_docs` / `list_doc_sections` / `extract_fields` / `validate_fields` / `plan_batch` / `process_document` | 直接调用 lab 实现（透传） | 否（只读，无副作用） |
| `write_result` / `start_batch` / `finish` | `ControlPlane.call` → `Gateway.invoke(pre_approved=True)` | 是 |

## ToolSpec 关键字段

| 工具 | side_effect | 幂等键 | verify | compensate |
|---|---|---|---|---|
| `lab.write_result` | write | `{task_id}:{args._idem}`（`_idem = sha256(tool+args)[:16]`） | 读回 `lab_state.json` 的 `results[doc_id] == args.fields` | `auto` → `lab.undo_write_result` |
| `lab.start_batch` | write | 同上 | 读回 `batch_id` | `none` |
| `lab.finish` | write | 同上 | 读回 `finished` | `none` |

`_idem` 由服务端按 `(tool, 归一化 args)` 计算后注入；同参数重试命中同一幂等键。

## 运行

```powershell
# 1) 直接走 MCP stdio（不启动 DSH、不调模型）
python controlplane/evidence_client.py --state-dir controlplane/evidence/run

# 2) 崩溃恢复证据
python controlplane/recovery_demo.py --state-dir controlplane/evidence/recovery

# 3) 交互式 DSH（源码 0.2.2-rc.5，端口 3081；不碰 3080 的 m2-web）
powershell -File spike/m2-gw/start_web.ps1
```

## 证据文件

| 文件 | 内容 |
|---|---|
| `evidence/mcp-client.log` | 12 工具列表、start_batch→read→extract→validate→write×2、`DEDUP {...}` |
| `evidence/recovery.log` | `CRASH` → `RECOVERED`（`dedup_hit=true`、lab 写入数仍为 1）、`AUDIT_CHAIN ok` |
| `evidence/dsh-path.txt` | 真实 DSH Web 会话下的 L1 审计、journal、audit kinds、trajectory |
| `evidence/run*/` | 每次 MCP 运行的 state.db / journal / audit / trajectory / lab_state |

## 与方案 A 设计的偏差（如实登记）

1. **没有把 DSH 的 `callId` 传进网关**：MCP stdio 协议不向 server 暴露 `callId`。
   改为按 `(tool, args)` 的确定性幂等键去重；同一调用重试仍是 `dedup_hit=true`、副作用一次，
   但 `tool_calls` 会各占一行（重试行是 dedup 命中行）。
2. **审批不在这里重做**：DSH L1 已裁决，网关用 `pre_approved=True` 执行；因此
   `approval_id` 目前只在直连调用时可传，Web 路径传不了（L1 的审批单号不暴露给 MCP server）。
3. **`process_document` 仍然直连**：它是 lab 的条件注册工具（`LAB_COMPOSITE=1` 才有），
   会内部调用 write，所以本 server 在它存在时按只读透传，不纳入控制面（默认关闭）。
4. **不做 DSH 的 headless 冒烟**：`m2-gw` 用的是 web bundle，`--json` 不是它的参数；
   headless 需要用 base+headless bundle 另建 profile。

## DSH 路径的语义边界（务必先读）

1. **MCP 不带 DSH 的 `callId`**：stdio 协议不向 server 暴露本次调用的 `callId`，网关以自己的
   `tc-xxxx` 作为 `tool_call_id`，并用确定性幂等键 `sha256(tool, args)[:16]` 去重。
2. **这不是严格一调用一行**：同一次逻辑调用被重试时会新增一行 `tool_calls`（dedup 命中行），
   但副作用不会重复；`dedup_hit=true`，且 `receipt` 与首次相同。
3. **审批不在网关重做**：L1 已裁决，网关用 `pre_approved=True` 执行；L1 的审批单号不暴露给
   MCP server，Web 路径无法传入 `approval_id`（仅直连调用可传）。
4. **只读工具完全绕开控制面**：不产生 journal/audit/trajectory 行（没有副作用可记账）。
6. **审计记录带拒绝原因**：`verify.failed` 的 `fields` 现在包含 `reason`（如 `finish_incomplete: pending=[...]`）
   与 `pending_docs`；哈希链仍完整。
5. **`--state-dir` 建议绝对路径**：相对路径按当前工作目录解析；两个脚本都会先 `resolve()`，
   避免出现 `harness-v1/harness-v1/...` 这类重复前缀。
