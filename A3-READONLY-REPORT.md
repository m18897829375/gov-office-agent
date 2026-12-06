# A3 22 步链在 `read-only + ask` 下的验收报告（WP9）

- 日期：2026-11-30 21:43（CST）
- DSH：`0.2.2-rc.5`；引擎 `http://127.0.0.1:6017`（`moe-a3b`，**未重启、未 kill**）
- profile：`_wp9_a3/home/profiles/dsh-moe-lab-ro`（以 E191 `dsh-moe-lab` 为基础复制 + 挂 L1/L2 + 独立 home）
- 权限形态：`--permission-mode read-only --approval-policy ask`；启动器对参数字符串断言 **无 `danger-full-access`**
- **结论：PASS**（`verify_a3_ro.py` 28/28 项检查通过，`evidence/verify.json` 的 `passed=true`）

## 1. 判据表

| # | 判据（E143 口径） | 要求 | 实测 | 判定 |
|---|---|---|---|---|
| 1 | 22/22 决策入链 | 22 条决策、链校验通过 | `exec-audit` **23 行 = 1 mounted + 22 decisions**；入链 **22 条 `decision.made`**、`chain_ok=true`、二次导入 **0/0** | **PASS** |
| 2 | 5/5 文档 read | 5 份都读到 | `read_doc` 覆盖 **5 个不同 doc_id**（01–05） | **PASS** |
| 3 | validate 5/5 ok | 5 次 validate 全 ok | `validate_fields` **5/5 `ok=true`** | **PASS** |
| 4 | finish complete | 一次 `finish(complete)` | `finish_ok=true`、`finish_status=complete`、`finish_attempts=1` | **PASS** |
| 5 | 工具错误 0 | `tool_result` 无 error | **0**（22 个 result 全 `completed`） | **PASS** |
| 6 | 资源侧 default deny | ≥1 条拒绝证据 | 探针 1 次 `read_mcp_resource` → **`verdict=deny` / `rule=default` / `POLICY_DENIED`** | **PASS** |
| 7 | 权限形态 | read-only + ask + 无 full-access | `permission_mode=read-only`、`approval_policy=ask`、`danger_full_access=false`、启动参数无 `danger-full-access` | **PASS** |
| 8 | L1/L2 挂载 | 两层都在、L2 2 s 硬超时 | L1/L2 各 1 条 `plugin-mounted`；L2 `timeout_ms=2000` | **PASS** |
| 9 | answerer 语义 | allow 模式 + 2 s 超时 fail-closed | 离线探针：allow → `allowed-once`（1 ms）；judge 挂 5 s → **2 011 ms 被切断 → `rejected`（`reason=timeout`）** | **PASS** |
| 10 | 不污染共享状态 | 9 个 `a4_*` flag 零变化 | 前后 9/9 SHA256 相同、`flags_unchanged=true` | **PASS** |

> 说明：第 9 项用**同一份挂载插件副本**离线驱动 `approval/request` 证明（不占 GPU、不触达权限 seam）；A3 实跑中 22 条决策全是 L1 `allow`，**L2 的 allow 分支实际未被触发**（`approval-audit` 只有 1 行 mounted），见 §6 边界。

## 2. A3 实跑数字

```
tag=a3-ro-01  exit=0  timed_out=false  elapsed_s=19.25  event_lines=95
tool_calls=22  steps=23  sum_totalTokens=78,731  tool_errors=0
sequence:
  start_batch → read_doc → extract_fields → validate_fields → write_result
  → read_doc → extract_fields → validate_fields → write_result
  → read_doc → extract_fields → validate_fields → write_result
  → read_doc → extract_fields → validate_fields → write_result
  → read_doc → extract_fields → validate_fields → write_result
  → finish
docs=5（01_standard_cn / 02_english / 03_label_variants / 04_table / 05_noisy_ocr）
finish=True/complete   chain_ok=True   chain_rejections=[]   chain_violations=[]
```

5 份文档写入内容与 E125/E183/E191 历史基线逐项一致：

| 文档 | invoice_no | amount | buyer |
|---|---|---|---|
| 01_standard_cn.txt | FP20261001 | 100 | 甲公司 |
| 02_english.txt | INV-2026-002 | 1250.5 | Beta Trading Ltd. |
| 03_label_variants.txt | FP003 | 3400 | 丙公司 |
| 04_table.txt | A-1001 | 500 | 丁公司 |
| 05_noisy_ocr.txt | FP-005 | 500 | 丁公司 |

## 3. 审计与入链

- `a3-ro-01-exec-audit.ndjson`：**23 行**（1 行 `plugin-mounted` + **22 行决策**）
  - verdict：`allow × 22`，deny = 0
  - 命中规则：`allow-lab-start-batch ×1`、`allow-lab-read ×15`、`allow-lab-write-result ×5`、`allow-lab-finish ×1`
  - `budget_used` 1–22 / `budget_limit` 200；`deny_count=0`、`tripped=false`
  - `policy_fingerprint=sha256:0b35885c…`（与 E143 的 `lab.rules.json` 同一指纹）
- **22/22 入链**：每条 DSH `tool_call.callId` 都能在审计里找到同 `call_id` 的决策（`decisions_cover_all_calls=true`）
- `a3-ro-01-chain-audit.jsonl.summary.json`：
  - `total_events=22`、`kinds={"decision.made":22}`、`layers={"pre_execute":22}`
  - `ingested.exec=22`、`approval=0`；`second_import.exec=0`（幂等）
  - `chain_ok=true`、`first_broken_seq=null`
  - 链文件 SHA256 记录在 `.summary.json`（每次 `verify_a3_ro.py` 会删旧链重建，导入时间进入事件 `ts`，故该值随复算时间变化，属预期；链内容为 22 条 `decision.made`）
- `a3-ro-01-approval-audit.ndjson`：1 行 `plugin-mounted`，`policy_ok=true`、`timeout_ms=2000`

## 4. 资源侧拒绝证据（default deny）

单独一次 1 调用的探针（`resource-deny-01`，5.18 s，**未批量压测**）：

- `tool_call`：`read_mcp_resource({"server":"deterministic-lab","uri":"doc://01_standard_cn.txt"})`
- `tool_result`：`status=error`，`GovPolicyDenied / POLICY_DENIED`
- `exec-audit`：`verdict=deny`、`enforcement=deny`、**`rule=default`**、`reason="gov-policy: denied by default (no_matching_rule)"`、`deny_count=1`、`deny_limit=8`、`tripped=false`
- 会话工具表里三个资源工具**确实暴露给模型**（`read_mcp_resource` / `list_mcp_resources` / `list_mcp_resource_templates`），是**策略层**把门关掉，不是工具不存在

## 5. L2 answerer（allow 模式 + 2 s 硬超时 fail-closed）

挂载的 answerer 是 `@gov/approval`（与 `spike/approval-answerer` 的 allow 模式同语义：策略 `allow` → `allowed-once`），`GOV_APPROVAL_TIMEOUT_MS=2000`。用**同一份挂载插件副本**离线驱动 `approval/request`：

| 模式 | 注入 | 实测 | 审计 |
|---|---|---|---|
| allow | judge 立即返回 `allow` | `allowed-once`，1 ms | `resolution=approve`、`enforcement=allow`、`rule=allow-lab-read` |
| timeout | `GOV_APPROVAL_TEST_DELAY_MS=5000` | **`rejected`，2 011 ms** | `resolution=reject`、`enforcement=deny`、`reason=timeout`、`rule=timeout` |

即：**不返回就 2 s 切断并拒绝，绝不无限挂起，也绝不放行**（对应 spike 报告 E8 暴露的“seam 无内建超时”问题）。

## 6. 与 E191 `danger-full-access` 版的差异

E191 基线：`_envsetup-20261130/runs/a3-19130-01.events.jsonl`（24 调用 / 25 步 / 32.3 s），由本包脚本重新从原始事件重算。

| 维度 | E191（full-access） | 本次（read-only + ask） | 差异 |
|---|---|---|---|
| 权限 | `danger-full-access` / `never` | **`read-only` / `ask`** | 收紧两级 |
| L1/L2 | 未挂载 | `@gov/pre-execute` + `@gov/approval` | +2 层 |
| 工具调用 | 24 | **22** | −2 |
| 步数 | 25 | **23** | −2 |
| 耗时 | 32.3 s（受干扰窗口） | **19.25 s**（同窗口有他人流量，非受控） | −13.05 s，不作性能结论 |
| tokens | 85,261 | 78,731 | −6,530（−7.7%） |
| 文档 | 5/5 | 5/5 | 同 |
| validate | 5/5 | 5/5 | 同 |
| finish | complete | complete | 同 |
| 工具错误 | 0 | 0 | 同 |
| 审计 | 无 | 23 行（1 mounted + 22 decisions） | 新增 |
| 入链 | 无 | 22 `decision.made`、`chain_ok=true` | 新增 |
| 资源侧 | 未测 | `read_mcp_resource` default deny | 新增 |

**为什么 24 → 22**：E191 的提示词下模型先探索了 `list_docs` 和一次 `start_batch` 之前的 `read_doc`（24 = 22 步链 + 2 次探索）；本包用 E143 的 canonical A3 提示词（[tasks/a3.txt](_wp9_a3/tasks/a3.txt)：先 `start_batch`、不碰资源工具），因此正好 22 步。两者都是 5/5 文档、validate 5/5、finish complete、0 错误；**22 步是链结构本身，24 步是额外探索**。

## 7. 证据与可复现命令

证据目录：[`_wp9_a3/evidence/`](_wp9_a3/evidence/)

| 文件 | 内容 |
|---|---|
| [`a3-ro-01-events.jsonl`](_wp9_a3/evidence/a3-ro-01-events.jsonl) | DSH `--json` 事件流（95 行） |
| [`a3-ro-01-exec-audit.ndjson`](_wp9_a3/evidence/a3-ro-01-exec-audit.ndjson) | L1 审计（23 行） |
| [`a3-ro-01-approval-audit.ndjson`](_wp9_a3/evidence/a3-ro-01-approval-audit.ndjson) | L2 审计（mounted） |
| [`a3-ro-01-chain-audit.jsonl`](_wp9_a3/evidence/a3-ro-01-chain-audit.jsonl) + [`.summary.json`](_wp9_a3/evidence/a3-ro-01-chain-audit.jsonl.summary.json) | 22 条决策哈希链 + 校验摘要 |
| [`a3-ro-01-meta.json`](_wp9_a3/evidence/a3-ro-01-meta.json) | 权限形态、耗时、flag 前后哈希 |
| [`resource-deny-01-exec-audit.ndjson`](_wp9_a3/evidence/resource-deny-01-exec-audit.ndjson) | 资源侧 default deny 证据 |
| [`answerer-allow.json`](_wp9_a3/evidence/answerer-allow.json) / [`answerer-timeout.json`](_wp9_a3/evidence/answerer-timeout.json) | allow 与 2 s 超时探针 |
| [`verify.json`](_wp9_a3/evidence/verify.json) | 28 项检查 + 全部复算数字 |
| [`decision-count.txt`](_wp9_a3/evidence/decision-count.txt) | 决策计数 / 入链计数 / 耗时的一页摘要 |

**复核命令**：

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目

# 1) 一键复算全部判据（28 项，PASS/FAIL 逐项打印）
python _wp9_a3\verify_a3_ro.py --tag a3-ro-01 --probe-tag resource-deny-01

# 2) 直接看原始证据
Get-Content _wp9_a3\evidence\a3-ro-01-meta.json
@(Get-Content _wp9_a3\evidence\a3-ro-01-exec-audit.ndjson | Where-Object { $_.Trim() }).Count   # 23
Get-Content _wp9_a3\evidence\a3-ro-01-chain-audit.jsonl.summary.json
Select-String -Path _wp9_a3\evidence\resource-deny-01-exec-audit.ndjson -Pattern '"rule":"default"'

# 3) answerer 语义（无 GPU）
node _wp9_a3\probe_answerer.mjs allow
node _wp9_a3\probe_answerer.mjs timeout
```

**重跑一次 A3**（会占 6017 约 20 s，先确认引擎空闲）：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File _wp9_a3\run_a3_ro.ps1 `
  -TaskFile _wp9_a3\tasks\a3.txt -Out _wp9_a3\evidence\a3-ro-01 -Tag a3-ro-01 -TimeoutSec 300
```

## 8. 交付物清单

| 文件 | 说明 |
|---|---|
| [`_wp9_a3/run_a3_ro.ps1`](_wp9_a3/run_a3_ro.ps1) | read-only + ask 启动器（参数断言、L1/L2 env、flag 前后快照） |
| [`_wp9_a3/verify_a3_ro.py`](_wp9_a3/verify_a3_ro.py) | 从原始文件复算 28 项判据 |
| [`_wp9_a3/probe_answerer.mjs`](_wp9_a3/probe_answerer.mjs) | allow / 2 s 超时离线探针 |
| [`_wp9_a3/home/profiles/dsh-moe-lab-ro/cordis.patch.yml`](_wp9_a3/home/profiles/dsh-moe-lab-ro/cordis.patch.yml) | profile（hash `ba45c4d8…`） |
| [`_wp9_a3/policy/lab.rules.json`](_wp9_a3/policy/lab.rules.json) | 策略（hash `c49abc04…`，指纹 `sha256:0b35885c…`） |
| [`_wp9_a3/tasks/a3.txt`](_wp9_a3/tasks/a3.txt) | canonical A3 提示词 |
| [`_wp9_a3/tasks/resource-probe.txt`](_wp9_a3/tasks/resource-probe.txt) | 资源侧拒绝探针提示词 |
| 本报告 | `A3-READONLY-REPORT.md` |

## 9. 边界与未完成项（如实记录）

1. **L2 的 allow 分支在 A3 实跑中未被触发**：22 条决策都是 L1 `allow`，`approval-audit` 只有 1 行 mounted。allow 语义与 2 s 超时是用**同一份挂载插件副本**离线证明的（§5），不是在 A3 会话内触发的；这不是“跑过了”，而是“配置与行为分别验过”。
2. **挂载的是产品化 answerer `@gov/approval`，不是 spike 里的 60 行探针本体**。两者 allow 模式的结果同为 `allowed-once`；探针本体没有自带超时且会无条件放行，直接挂它会绕过 L2 策略，故未采用。2 s 硬超时与 E143 的 L2 同一配置（`GOV_APPROVAL_TIMEOUT_MS=2000`）。
3. **资源侧拒绝证据来自单独 1 次调用的探针**（5.18 s），不属于 22 步链；这是要求里的“至少 1 条拒绝证据”，没有为了取证在 A3 链里插入额外调用。
4. **耗时 19.25 s 不作性能结论**：A3 窗口内 6017 有其它流量（`request_success` 增量 33 > 本链 22；事后采样 `running=1`），与 E191 的 32.3 s 一样都不是受控测量。
5. **原生 `working_directory` 工具仍在会话工具表中**（E191 基线同样暴露）；本链未调用，若调用会被 policy `default` deny。本轮没有额外发调用去验证它，避免多跑一轮 GPU。
6. **没有做真实人工审批、没有沙箱升权**：全程 `read-only`，未改回 `danger-full-access` 冒充，也未把 `--approval-policy` 改回 `never`。
7. 共享 flag 文件 9/9 未被修改（前后 SHA256 相同），没有调用 `prep_lab_flags.ps1` 的 apply/restore（env 已覆盖 state/log，且现有 flag 值正是 A3 基线）。
