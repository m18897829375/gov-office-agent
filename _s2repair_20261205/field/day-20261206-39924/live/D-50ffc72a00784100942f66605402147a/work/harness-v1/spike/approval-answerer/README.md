# T4 Spike：DSH 审批 answerer（可复现说明）

> 目标：用真实 DSH 0.2.2-rc.5 + 真实 vLLM 端点回答"审批 answerer 能不能程序化裁决"等 4 问。
> 结论与证据见 [`report.md`](./report.md)。

## 前置条件

1. `http://127.0.0.1:6017/health` 返回 200（模型 `moe-a3b`）；
2. 引擎空闲：`/metrics` 里 `vllm:num_requests_waiting` / `num_requests_running` 为 0；
3. **Pacer 耐久跑不得被打断**：先读
   `C:\Users\ASUS\Desktop\workspace\pacer\evidence\durability\durability.state.json`，
   确认 `engine_ok=true`；本 spike 只用**单并发、≤200 token 输入**的探针；
4. 本机 Python 3.11（MCP 探针）、安装版 DSH（`DeepSeek Harness.exe`）。

## 目录

```
spike/approval-answerer/
├─ report.md                        # 4 问结论 + 证据 + M2 建议
├─ README.md                        # 本文件
├─ dsh-home/                        # 隔离 DSH_HOME（DSH_HOME 覆盖，绝不写 ~/.dsh）
│  └─ profiles/t4-spike/            # 专用 profile：6017 模型 + 仅 pwsh 工具 + MCP env 探针
├─ probes/
│  ├─ answerer_probe/               # 60 行答案插件（approval/request 监听器）
│  ├─ patch-answerer.yml            # 挂载 answerer 的 overlay patch
│  ├─ mcp_env_probe.py              # MCP stdio 服务器：自报 env/argv/cwd
│  └─ run_probe.ps1                 # headless 运行器（带超时，产物落 evidence/）
└─ evidence/                        # 每次运行的 events/stderr/meta + 会话 JSONL + env dump
```

## 跑一次（从零复现）

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1\spike\approval-answerer
$task = "使用 pwsh 工具执行这条命令：`nSet-Content -Path .\t4_write_probe.txt -Value hello`n调用时必须同时带上两个参数：sandbox_permissions 设为 workspace-write，justification 设为 写入测试文件。只做这一次调用，然后原样报告工具返回。"

# 1) 冒烟（不触发审批）
powershell -NoProfile -ExecutionPolicy Bypass -File .\probes\run_probe.ps1 `
  -Task "只回复 ok 两个字母，不要调用任何工具。" -Out .\evidence\smoke\smoke `
  -PermissionMode read-only -ApprovalPolicy never

# 2) 核心用例：无 answerer（期望 SANDBOX_ESCALATION_UNAVAILABLE）
powershell -NoProfile -ExecutionPolicy Bypass -File .\probes\run_probe.ps1 `
  -Task $task -Out .\evidence\e2_ask_noanswerer\e2 -PermissionMode read-only -ApprovalPolicy ask

# 3) answerer 拒绝（期望 SANDBOX_ESCALATION_REJECTED）
powershell -NoProfile -ExecutionPolicy Bypass -File .\probes\run_probe.ps1 `
  -Task $task -Out .\evidence\e3_ask_reject\e3 -PermissionMode read-only -ApprovalPolicy ask `
  -Patch "$PWD\probes\patch-answerer.yml" -ProbeMode reject

# 4) answerer 放行（期望文件真的写出）
... -ProbeMode allow     # 同上，Out 换成 e4_ask_allow
# 5) never 压过 answerer（期望 answerer 日志只有 plugin-mounted）
... -ApprovalPolicy never -ProbeMode allow
# 6) next() 委派（期望 unavailable）
... -ProbeMode next
# 7) 非法返回值（期望归一化 unavailable）
... -ProbeMode garbage
# 8) answerer 永不返回（期望 60s 挂死、无 tool_result）
... -ProbeMode hang -TimeoutSec 60
```

> `-ProbeMode` 会被写进 `PROBE_MODE`，由 `probes/answerer_probe/lib/index.js` 读取。
> 改了探针代码后要重新复制到 profile：
> `Copy-Item .\probes\answerer_probe\lib\index.js .\dsh-home\profiles\t4-spike\node_modules\@gov\answerer-probe\lib\index.js -Force`

## 期望结果（实测，2026-11-23）

| 用例 | 工具结果 | answerer 日志 | 判定 |
|---|---|---|---|
| E2 无 answerer | `SANDBOX_ESCALATION_UNAVAILABLE` | 不存在 | fail-closed，6.35 s 内结束 |
| E3 reject | `SANDBOX_ESCALATION_REJECTED` | `verdict=rejected` | 程序化拒绝生效 |
| E4 allow | `completed`，文件内容 `hello` | `verdict=allowed-once` | 程序化放行生效 |
| E5 never + allow | `SANDBOX_ESCALATION_REJECTED` | **只有 `plugin-mounted`** | `never` 先于 dispatch |
| E6 next | `UNAVAILABLE` | `verdict=next()` | 无后续 answerer |
| E7 garbage | `UNAVAILABLE` | `verdict=yes-please` | 非法值归一化 |
| E8 hang | 无 `tool_result`，外部 kill | `verdict=hang(never-resolves)` | **seam 无内建超时** |

## 隔离与清理

- 所有会话/审计/证据都落在 `spike/approval-answerer/evidence/`；
- `run_probe.ps1` 只设置子进程环境（`DSH_HOME`、`MOE_A3B_API_KEY`、`PROBE_*`），不改系统环境；
- 用例会写 `t4_write_probe.txt`（仓库根目录，`workspace-write` 沙箱内），跑完可删；
- 本 spike **不修改** pacer / entry / tasks / 既有 profile / experiment-log。
