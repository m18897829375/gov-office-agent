# P1-01 交付报告：工具网关 + 状态服务 + 配置版本

> 日期：2026-11-30（Asia/Shanghai）｜ builder：P1-01（子代理 `p1-gateway`）
> 工作目录：`harness-v1/`（非 git；历史产物只读）
> 出口口径：**真实工具可接、崩溃可恢复** —— 本报告按此逐项给 PASS/FAIL，**不把未做的事写成做完**。

---

## 1. 五项结论（一句话版）

| # | 项 | 结论 | 关键证据 |
|---|---|---|---|
| ① | 真实工具接入样板 | **PASS**（样板，不是真政务系统） | `tools/adapters/gov_doc_stub.py`；`tests/test_gov_doc_stub.py` 9 条；六步管线/幂等/verify 回滚/补偿全跑通 |
| ② | 配置 / Prompt / 工具版本化 | **PASS** | `tools/version_registry.py` + `tools/versions.json`（11 组件、changelog）；`--check` 无漂移；`tools/regression_gate.py` 四步 PASS |
| ③ | 崩溃恢复（脚本化） | **PASS（SQLite dev 形态）** | `tools/crash_recovery_drill.py`：exit 9、unknown=1、副作用 1→1、duplicate=0、pending 1→0、审计链 OK；Postgres **未验证** |
| ④ | 拒绝风暴护栏联动 | **PASS（复用既有能力）** | 既有 P0-04/E144 `plugins/gov-pre-execute`；新增 `tools/deny_storm_drill.py` 取证：阈值 3 终止、cancel=1、audit=5、插件测试 9/9 |
| ⑤ | Postgres 切换 | **FAIL / 阻塞（未完成）** | `docs/p1-postgres-switch.md`；本机有 PG17/18 在跑但无可用凭据，且 `StateStore` 是 SQLite 专用；**未迁移、未在 PG 上跑测试** |

---

## 2. 测试与门禁（最终实测）

| 指标 | 结果 |
|---|---|
| P1-01 动手前基线 | **810 passed / 0 failed / 0 skipped**，100.45s（`_wp11_gw/raw/pytest-baseline-before.txt`） |
| 本任务新增测试 | **23 条**（`test_gov_doc_stub.py` 9 + `test_version_registry.py` 7 + `test_regression_gate.py` 7）→ **23 passed** |
| 最终全量 `PYTHONPATH=src python -m pytest -q` | **914 passed / 0 failed / 0 skipped**，108.16s（`_wp11_gw/raw/pytest-full.txt`） |
| 升级门禁 `tools/regression_gate.py` | **PASS**，116.5s：pytest 914 / 永久回归 15/15 / S3 回归集 27 行结构 OK / parity PASS（`_wp11_gw/raw/gate.json`） |
| 版本漂移 `version_registry.py --check` | **PASS**：11 个组件无漂移（`_wp11_gw/raw/versions-check.txt`） |
| 拒绝风暴插件测试 | **9 passed / 0 failed**（`node --test test/deny_guard.test.js`） |

> **914 的口径**：810（基线）+ 23（本任务）+ 81（并发工作流 P1-02/P1-03 在 23:05 后新增/修改的测试）。
> P1-01 的验收锚点是 810→833；914 是收口时整棵树实况，且 **0 failed / 0 skipped**。
> 并发文件清单与 hash 见 `_wp11_gw/external-changes.json`。

---

## 3. 幂等数字（`gov.doc.create`）

| 场景 | 结果 |
|---|---|
| 同参两次，**复用 call_id**（一次调用一行） | `tool_calls=1`（committed）、`dedup_hit=True`、`create_writes=1`、`docs=1` |
| 同参两次，**新 call_id** | `tool_calls=2`（两次 invoke 各一行）、`dedup_hit=True`、**真实执行 1 次**、`create_writes=1` |
| verify 失败（`_wrong_receipt`，真写但回执不一致） | `blocked=True`、`verify_failed:receipt_mismatch`、残留被 `gov.doc.delete` 删除（`docs=0`）、`compensation.applied(status=ok)`、死信 0 |
| 工具自报成功（`_fake_success`，未落库） | readback 识破 → `verify_failed`、`docs=0`、任务 blocked |
| 补偿可执行性 | `undo_for(gov.doc.create)==gov.doc.delete`；直接调用 undo → `{"deleted":1}` 且 readback 为 None |

---

## 4. 崩溃恢复数字（E145 口径）

流程：子进程写盘成功 → **commit 前 `os._exit(9)`** → 父进程重开 → 记录 `TOOL_OUTCOME_UNKNOWN`
→ `gateway.resume()` 按幂等键 readback 核实即提交（不再执行适配器）。

| 断言 | 实测 |
|---|---|
| 子进程退出码 | **9** |
| 崩溃后副作用（公文数 / create 次数） | **1 / 1** |
| `TOOL_OUTCOME_UNKNOWN` | **1 条**（envelope=`claimed`、tool_call=`pending`，写入 `recovery-ledger.jsonl`） |
| resume 结果 | **1 次**，`ok=true, dedup_hit=true` |
| 恢复后副作用 | **1**（`duplicate_side_effects=0`） |
| journal pending（前 → 后） | **1 → 0** |
| `tool_calls`（行数 / 状态） | **1 / committed** |
| 幂等 envelope（前 → 后） | **claimed → committed** |
| 任务状态 | **running**（未被误标 blocked） |
| 审计链 | `verify_chain() == (True, None)` |
| 文档内容/发文单位 | 与崩溃前一致 |

产物：`_wp11_gw/raw/crash-drill/`（`pre-resume-state.json`、`recovery-ledger.jsonl`、`drill-summary.json`、`gov_docs.json`、`runtime/*`）。

> `TOOL_OUTCOME_UNKNOWN` 记录在**恢复台账**，未伪造审计事件：Python 网关的
> `AuditKind` 只有 7 类固定事件，没有该术语（它来自 DSH loop 侧）。

---

## 5. 拒绝风暴护栏数字（复用 P0-04/E144）

- **复用，不新增**：`plugins/gov-pre-execute` 的 `GOV_MAX_DENIES`；
  本任务只加 `tools/deny_storm_drill.py`（取证脚本）和文档。
- 场景：`GOV_MAX_DENIES=3`，连续 5 次 `write`（策略 require_approval → L1 deny）：

| 调用 | 返回 | deny_count | tripped | 派发 |
|---|---|---|---|---|
| #1/#2 | `deny` | 1/2 | false | 否 |
| #3（阈值） | `cancel` / `DENY_LIMIT_REACHED` | 3 | true | 否 |
| #4/#5 | `cancel` / `SESSION_TRIPPED` | 3 | true | 否 |

- `agent.cancel` 恰好 **1** 次；`concludeTurn` **1** 次；审计决策 **5** 条 +
  `guard-abort(at=threshold)` **1** 条；插件既有测试 **9/9**。
- “审计落 blocked”按本项目真实字段口径：`tripped=true` + `enforcement=cancel`
  + `code=DENY_LIMIT_REACHED`（L1 没有名为 `blocked` 的字段，报告不伪造）。

---

## 6. 交付物

### 6.1 代码/脚本

| 路径 | 说明 |
|---|---|
| `tools/adapters/gov_doc_stub.py` | 公文系统写接口**样板**（JSON 持久化；可替换 backend/adapter） |
| `tools/version_registry.py` | 配置/Prompt/工具指纹登记、`--check` / `--bump` |
| `tools/versions.json` | 11 组件登记表（含 changelog） |
| `tools/regression_gate.py` | pytest + 15 条永久回归 + 27 条 S3 回归结构 + parity 门禁 |
| `tools/crash_recovery_drill.py` | 副作用落盘后、commit 前 `os._exit(9)` 的恢复演练 |
| `tools/deny_storm_drill.py` | 既有护栏的可复跑取证（不重造） |

> 注：`tools/` 目录与并发工作流 P1-02 共用；`tools/adapters/gov_system_stub.py`
> 属于 P1-02，不在 P1-01 交付范围。两个 `__init__.py` 已改为中性说明（列出两边内容），
> 避免互相覆盖造成误解。

### 6.2 文档

- `docs/p1-tool-gateway.md`：样板接入、12 字段、六步管线、FastMCP 1.27.0 下划线坑 + `mcp/` 不放 `__init__.py`
- `docs/p1-versioning.md`：指纹口径、登记表结构、`--check/--bump`
- `docs/p1-regression-gate.md`：四步门禁、27 条只做结构校验的诚实口径
- `docs/p1-crash-recovery.md`：E145 流程、台账字段、限制
- `docs/p1-deny-storm.md`：护栏链路、实跑数字、与 Python 网关分工
- `docs/p1-postgres-switch.md`：**未完成**说明、前提修正、步骤/验收/回滚

### 6.3 测试

- `tests/test_gov_doc_stub.py`（9）
- `tests/test_version_registry.py`（7）
- `tests/test_regression_gate.py`（7）

### 6.4 证据目录

`_wp11_gw/`：`changes.diff`、`existing-file-diff.patch`、`backup/`、`external-changes.json`、
`scripts/`、`raw/`（pytest/门禁/演练/版本/FastMCP/Postgres 原始输出）、`evidence.md`。

---

## 7. 复核命令

```powershell
cd harness-v1
$env:PYTHONPATH="src"

# 1) 全量测试（最终：914 passed / 0 failed / 0 skipped）
python -m pytest -q

# 2) 本任务新增 23 条
python -m pytest tests/test_gov_doc_stub.py tests/test_version_registry.py tests/test_regression_gate.py -q

# 3) 升级门禁（含 pytest；快速版加 --skip-pytest）
python tools/regression_gate.py
python tools/regression_gate.py --skip-pytest --json

# 4) 配置/Prompt/profile 漂移
python tools/version_registry.py --check

# 5) 崩溃恢复演练
python tools/crash_recovery_drill.py --json

# 6) 拒绝风暴取证（复用既有插件）
python tools/deny_storm_drill.py --json
node --test plugins/gov-pre-execute/test/deny_guard.test.js

# 7) FastMCP 下划线坑复现
python _wp11_gw/scripts/probe_fastmcp_underscore.py
```

---

## 8. 既有文件影响（唯一一处，已备份+diff）

`tests/test_scenario_pipeline.py` 的边界快照常量：

```diff
-    assert summary["boundary"]["src"]["digest"].startswith("sha256:7358865b")
+    # 归因 P1-02：gateway.py 增加身份注入审计字段，src 边界快照变化
+    assert summary["boundary"]["src"]["digest"].startswith("sha256:b0972850")
```

- **归因**：`src/gov_harness/gateway.py` 的 23:05:50 改动是并发工作流 **P1-02** 的
  身份注入审计字段（`tenant_id/args_digest/subject`），不是 P1-01；P1-01 未改任何
  `src/**` 文件。与 `deploy/bundle/tree/.../gateway.py` 旧拷贝 diff 可证。
- **只改快照常量**，行为断言/评分口径未动；改前备份
  `_wp11_gw/backup/tests/test_scenario_pipeline.py.bak`，old→new diff
  `_wp11_gw/existing-file-diff.patch`。
- **再漂移风险**：后续任何再改 `gateway.py` 的 PR 必须重新 re-derive 该常量并在 PR
  说明写 old→new（否则该测试会红）。

---

## 9. 阻塞项 / 未验证（不接受“已完成”的模糊表述）

1. **Postgres 未切换（FAIL/阻塞）**
   - 任务书前提“本机无 Postgres”与实测不符：本机 PG17/18 服务在跑、5432 可连、
     psql 18.3 存在、`psycopg2/asyncpg` 已装；但 `pg_hba` 要求 `scram-sha-256`，
     **没有本项目可用的库/角色/口令**（`psql -w` → `fe_sendauth: no password supplied`）。
   - 代码层面：`StateStore` 硬编码 `sqlite:///` + `PRAGMA` + `INSERT OR IGNORE`，
     调用方全部传文件路径；**“只换 URL”在当前实现里连入口都没有**。
   - 未建库、未迁移、未在 Postgres 上跑测试/演练；步骤/验收/回滚只是提案。
2. **样板不是真实政务系统**：不连政务专网、无签章/CA/真实公文编号；接入真实系统
   需实现同一 `GovDocBackend`/`ToolAdapter` 接口，并补鉴权、重试、限流、联调。
3. **27 条 S3 回归是结构/引用校验，不是 LLM 评分**：其中 1 条人工口径断言
   （`s3-dc-0024`）不是合法 Python 表达式，门禁登记 warning（26/27 可解析），
   **未修改只读评测集**，也没有拿历史基线分数冒充“已修复”。
4. **FastMCP 1.27.0 限制**：下划线开头参数在 `func_metadata` 直接 `InvalidSignature`；
   样板把注入键留在进程内适配器，MCP 暴露只保留业务参数（`mcp/` 不得放 `__init__.py`）。
5. **未覆盖**：Postgres/多写者/断电/跨机恢复、真实工具压测与合规验收、OPA 实跑 parity
   （本机无 `opa`，门禁为编译期一致性）。

---

## 10. 出口自评

- “**真实工具可接**”：**成立（样板级）** —— 同一 adapter/backend 接口即可替换真实系统，
  六步管线/幂等/verify/补偿都有回归测试与可执行证据。
- “**崩溃可恢复**”：**在 SQLite dev 形态成立** —— 副作用落盘后 commit 前宕机，恢复
  0 重复、状态一致、`TOOL_OUTCOME_UNKNOWN` 有台账；**Postgres 形态未验证**。

