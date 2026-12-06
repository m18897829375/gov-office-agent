# 崩溃恢复生产验证（P1-01 / ③）

> 代码：`tools/crash_recovery_drill.py` ｜ 测试：`tests/test_gov_doc_stub.py::test_crash_after_write_resume_has_no_duplicate_and_records_unknown`
> dev 形态：SQLite（`state.db`）+ NDJSON（`journal.ndjson` / `audit.jsonl`）+ JSON（`gov_docs.json`）

## 1. 口径（E145）

“崩溃”定义为：**副作用已经落盘，但 verify/commit 还没发生**，进程被 `os._exit(9)`
直接杀掉（不是抛异常、不是优雅退出）。恢复时必须满足：

1. 不得盲目重试不确定副作用的调用（有 call 无 result → **`TOOL_OUTCOME_UNKNOWN`**）；
2. 恢复先按幂等键**独立 readback 核对**，核实即提交、不再执行适配器；
3. 副作用恰好一次（0 重复）；
4. journal 无 pending、`tool_calls` 一行且 `committed`、幂等 envelope `committed`、
   审计哈希链完整、任务状态不被误改。

## 2. 演练流程

```
父进程：build_stub_runtime(root) → create_task(task-0001) → close
   ↓
子进程：invoke(gov.doc.create, {... "_crash_after_write": True})
        adapter: 原子写 gov_docs.json（临时文件 + fsync + os.replace）
        adapter: os._exit(9)          ← 副作用已落盘，verify/commit 未执行
   ↓
父进程：重开运行时
        1) 读 journal：1 条 begin、0 条 commit → pending=1
        2) 读幂等 envelope：status=claimed
        3) 把 pending 调用登记为 TOOL_OUTCOME_UNKNOWN → recovery-ledger.jsonl（先取证）
        4) gateway.resume(task)：
           - envelope claimed → adapter.readback() 读到已落盘公文
           - _commit(dedup_hit=True)：journal COMMIT + tool_calls committed + 审计
           - **不调用 adapter.execute**
        5) 断言（下表）
```

关键实现点：

- `os._exit(9)` 在适配器线程里调用也是**进程级退出**，不会只死线程；
- 公文后端写盘用 `tmp + flush + fsync + os.replace`，保证“崩溃后要么没有、要么完整”；
- `writes` 是**只追加**日志：`create_writes()==1` 才能证明没有第二次真实写
  （只看文档数量无法区分覆盖写）；
- 恢复台账在 resume **之前**写盘，即使 resume 再次崩溃也留有 `TOOL_OUTCOME_UNKNOWN`。

## 3. 台账字段（`recovery-ledger.jsonl`，每行一条）

```json
{
  "schema_version": 1,
  "task_id": "task-0001",
  "step": 1,
  "call_id": "tc-0001",
  "tool": "gov.doc.create",
  "idempotency_key": "task-0001:doc-crash-001",
  "journal_phase": "begin",
  "journal_entry_id": 1,
  "envelope_status": "claimed",
  "tool_call_status": "pending",
  "outcome": "TOOL_OUTCOME_UNKNOWN",
  "reason": "journal begin without commit; side effect may or may not exist",
  "recorded_at": "2026-11-30T15:05:04+00:00"
}
```

> 说明：Python 网关的 `audit.AuditKind` 只有 7 类固定事件，不包含
> `TOOL_OUTCOME_UNKNOWN`（DSH loop 侧的术语）。本演练把它记录在**恢复台账**里，
> 不改既有审计契约、不伪造审计事件。台账是恢复器的输出，属于可审计证据。

## 4. 实跑结果（2026-11-30）

```text
[crash-drill] PASS child_exit=9 unknown=1 effects=1->1 duplicates=0
              journal_pending=0 audit_chain_ok=True
```

| 断言 | 实测 |
|---|---|
| 子进程退出码 | 9 |
| 崩溃后副作用（公文数 / create 次数） | 1 / 1 |
| `TOOL_OUTCOME_UNKNOWN` 记录 | 1 条（envelope=claimed、tool_call=pending） |
| resume 调用数 / 结果 | 1 / `ok=true, dedup_hit=true` |
| 恢复后副作用 | 1（**0 重复**） |
| journal pending（恢复前 → 后） | 1 → 0 |
| `tool_calls`（行数 / 状态） | 1 / `committed` |
| 幂等 envelope（前 → 后） | `claimed` → `committed` |
| 任务状态 | `running`（未被误标 blocked） |
| 审计链 | `verify_chain() == (True, None)` |
| 文档内容/发文单位 | 与崩溃前一致 |

产物：`_wp11_gw/raw/crash-drill/` 下 `pre-resume-state.json`、`recovery-ledger.jsonl`、
`drill-summary.json`、`runtime/{state.db,journal.ndjson,audit.jsonl}`、`gov_docs.json`。

## 5. 运行

```powershell
cd harness-v1
$env:PYTHONPATH="src"
python tools/crash_recovery_drill.py            # 人读
python tools/crash_recovery_drill.py --json     # 机器可读
python -m pytest tests/test_gov_doc_stub.py -q
```

默认工作目录 `_wp11_gw/raw/crash-drill`（每次运行前清空）；`--root` 可改。

## 6. 限制 / 未验证

- **Postgres 未验证**：本机有 PostgreSQL 17/18 服务，但没有本项目可用的数据库/口令，
  且 `StateStore` 的 SQL 是 SQLite 方言；切换步骤与阻塞证据见
  `docs/p1-postgres-switch.md`。**没有**在 Postgres 上跑过本演练。
- 未覆盖：断电/文件系统损坏、网络分区、多写者并发、跨机恢复；
- `journal.ndjson` 与 `state.db` 的双写一致性依赖单写者；多进程同时写会触发
  `JournalError(id mismatch)`（既有 fail-closed 行为）；
- 恢复台账是演练脚本的产物，尚未接入生产恢复服务（尚无恢复服务）。
