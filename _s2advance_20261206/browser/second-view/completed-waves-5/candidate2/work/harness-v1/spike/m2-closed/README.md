# m2-closed：M2 收口 spike（A3 五文档 22 步链在"无 danger-full-access"下跑通）

- 任务：T12 = M2 出口判据验证
- 日期：2026-11-23
- 被测链路：DSH 0.2.2-rc.5 + `moe-a3b@127.0.0.1:6017`（真实 GPU 引擎）+ `deterministic-lab` MCP
- 隔离：`DSH_HOME=harness-v1/spike/m2-closed/dsh-home`，**未触碰** `runs/h0-20261117/**`、`workspace/tasks/**`

## 1. 生产权限形态（与 H0 的关键差异）

| 项 | H0 实验 | 本 spike（M2 收口） |
|---|---|---|
| `--permission-mode` | `danger-full-access` | **`read-only`** |
| `--approval-policy` | `never` | **`ask`** |
| 策略层 | 无（只靠 prompt 自律） | **L1 `tools/pre-execute` 策略闸门 + L2 审批 answerer** |
| 审计 | MCP 工具日志 | 插件 NDJSON → **同一条 hash 链**（`decision.made` / `tool.failed`） |
| 工具面 | 只留 MCP 工具 | MCP 工具 + **`pwsh`（仅负向对照）**，其余原生工具全关 |
| 启动参数断言 | — | `danger_full_access=false`（runner 启动前 `-match` 检查，命中即抛错） |

策略文件：`policy/lab-policy.yaml` + `policy/lab-tools.yaml` → `policy/lab.rules.json`
（`policy_fingerprint = sha256:0b35885c…`，与审计行逐条对应）。

## 2. 目录

```
spike/m2-closed/
├─ profile/                 # 权威来源：package.json / cordis.yml / cordis.patch.yml
├─ run_m2_close.ps1         # 运行器：同步 profile + 插件 → 启动 headless → 收证据
├─ policy/                  # lab-policy.yaml / lab-tools.yaml / lab.rules.json
├─ tasks/                   # a3.txt（复用 H0 的 task-h0-4-a3.txt，见 §5）/ smoke / negative / import_chain.py
└─ evidence/                # 见 §4
```

`run_m2_close.ps1` 每次运行前会把 `profile/` 与 `harness-v1/plugins/` 同步进
`dsh-home/profiles/m2-closed/`（单一事实源，避免手工拷贝漂移），并清空本次前缀的旧证据文件。

## 3. 复现

```powershell
cd harness-v1/spike/m2-closed

# 冒烟（1 次工具调用，~9 s）
powershell -File .\run_m2_close.ps1 -TaskFile .\tasks\smoke.txt -Out .\evidence\smoke `
  -StatePath .\evidence\state\smoke-tool_state.json -MaxCalls 10 -TimeoutSec 120

# A3 五文档 22 步链（~20 s）
powershell -File .\run_m2_close.ps1 -TaskFile .\tasks\a3.txt -Out .\evidence\a3-final `
  -StatePath .\evidence\state\a3-final-tool_state.json -MaxCalls 200 -TimeoutSec 900

# 判定（必须带 --tools，否则 per_doc 为空会误判）
python C:\Users\ASUS\Desktop\workspace\runs\h0-20261117\scripts\summarize_a3.py `
  --events .\evidence\a3-final-events.jsonl `
  --state .\evidence\state\a3-final-tool_state.json `
  --tools .\evidence\state\a3-final-tool_state.tool_calls.jsonl `
  --meta .\evidence\a3-final-meta.json `
  --before .\evidence\a3-final-metrics-before.prom --after .\evidence\a3-final-metrics-after.prom `
  --label m2-closed-a3-final --out .\evidence\verify.json

# 审计入链 + 幂等复验
python .\tasks\import_chain.py --exec-audit .\evidence\a3-final-exec-audit.ndjson `
  --approval-audit .\evidence\a3-final-approval-audit.ndjson --chain .\evidence\chain-audit.jsonl
```

## 4. 证据索引

| 文件 | 内容 |
|---|---|
| `evidence/verify-a3-final.json` | canonical 判定（`passed=true`）+ 完整工具序列 |
| `evidence/a3-final-{events,meta,stderr}.jsonl/log` | NDJSON 事件流、启动元数据（含 `danger_full_access=false`） |
| `evidence/state/a3-final-tool_state.json` + `.tool_calls.jsonl` | 服务端状态机 + MCP 工具日志（22 行） |
| `evidence/a3-final-{exec,approval}-audit.ndjson` | L1/L2 审计（22 条决策 + 2 条 `plugin-mounted`） |
| `evidence/chain-audit.jsonl(.summary.json)` | 22 条 `decision.made`、`chain_ok=true` |
| `evidence/engine-{before,after}.txt` | 6017 `num_requests_running/waiting`（前后均 0/0） |
| `evidence/mcp-allowlist.txt` | 「profile 里只有 1 个 MCP server」的静态断言 |
| `evidence/negative2-*` | 负向对照（`pwsh` 被拒、文件不存在、正常退出） |
| `evidence/chain-negative.jsonl` | 负向审计入链（1 `decision.made` + 1 `tool.failed`） |
| `evidence/negative-*` + `negative-loop-finding.md` | **发现**：deny 不终止 turn，模型可循环（345 次决策 → 180 s 超时） |

## 5. 与 H0 的关系

- A3 任务文件**逐字复用** `runs/h0-20261117/artifacts/task-h0-4-a3.txt`（753 B，`batch_id=h0-a3-20261117-01`），未改一字；
- `deterministic-lab` 的 flag 文件仍在 `workspace/tasks/`（未改）：`a4_expected_docs.txt` 本就是 5 文档、`a4_chain_*` 本就是 baseline（serial=0 / plan=0 / max_finish=3）；
  **`LAB_STATE_PATH` 走 env 优先生效**（`deterministic_lab_server.py:123–127`），所以每个 run 的状态与工具日志都落在本 spike 目录，不污染共享路径；
- 历史基线为 22 次工具调用（`start_batch` + 5×4 + `finish`），本次**逐项一致**。

## 6. 已知边界

- `read-only` + `ask` 下，若策略把某 MCP 写工具判为 `require_approval`，L2 会 `reject(no_human_approver)`（M2 无人工审批台）；本 spike 因此给 `write_result`/`start_batch`/`finish` 配了 **reviewer allow**；
- deny 循环已在 **T13 修复**，见下节与 `evidence/negative-loop-finding.md`。

## 7. 拒绝风暴护栏（T13）

新增两个 env（均由 `run_m2_close.ps1` 透传，`-MaxCalls` / `-MaxDenies` 参数）：

| env | 语义 | 默认 |
|---|---|---|
| `GOV_MAX_TOOL_CALLS` | 只计 **allow 且派发** 的调用 | 50（0=不限） |
| `GOV_MAX_DENIES` | 计 **所有 fail-closed 拒绝**（含 `BUDGET_EXCEEDED`） | **8**（0=关闭） |
| `GOV_ABORT_MODE` | `abort`=阈值触发时 `agent.cancel()` 中止 turn；`none`=只 cancel+trip | `abort` |

达到阈值时：本次调用返回 `{kind:'cancel'}`（`code=DENY_LIMIT_REACHED`）→ `agent.cancel({kind:'hook'})` → session `tripped`（后续一律 `SESSION_TRIPPED`）。审计每行带 `deny_count/deny_limit/tripped/abort_mode`，并另记 `guard-abort` 事件。

实测（`evidence/guard/`，验收脚本 `tasks/verify_guard.py`，7 项验收全 PASS）：

| 场景 | 决策数 | 耗时 | exit | turn_end |
|---|---:|---:|---|---|
| 风暴·中止（`-MaxDenies 1`） | 2 | **8.63 s** | 1（aborted） | `hook:gov_deny_limit` |
| 风暴·不中止（`GOV_ABORT_MODE=none`） | 9 | 13.89 s | 0 | `completed` |
| A3 回归（`-MaxDenies 8`） | 22（0 deny） | 19.16 s | 0 | `completed` |

**取舍**：`agent.cancel` 把 `turn/end` 记为 `aborted`，headless CLI 因此 `exit=1`；要 exit 0 就用 `GOV_ABORT_MODE=none`，但决策上界会变弱（依赖 DSH 重复调用约束）。默认取 **abort**（硬上界优先）。
