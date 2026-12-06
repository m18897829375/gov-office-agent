# T10 / M2-b：审批 answerer 插件（L2）E2E 复现包

本目录是 **M2 插件层 L2** 的隔离验证环境：在真实 headless DSH（0.2.2-rc.5）+ 真实引擎（`moe-a3b@6017`）上，
同时挂载 **L1 `tools/pre-execute` 策略闸门** 与 **L2 `approval/request` 终端 answerer**，证明三件事：

| 用例 | 期望 | 实测（`evidence/`） |
|---|---|---|
| `case1-approve`（reviewer） | L1 放行 → 沙箱升权触发审批 → L2 判 `allow` → **approve** → 文件真实写入 | `resolution=approve`、`rule=allow-pwsh-write-reviewer`、产物核验 `exists=true / bytes=7 / sha256=cd2eca35… / content="hello\r\n"`，副本保留在 `evidence/case1-output/t10_allow.txt` |
| `case2-reject`（clerk） | L1 判 `require_approval` 并**转交**（`DEFERRED_TO_APPROVAL`）→ L2 判 `require_approval` → **reject**（无人工审批台）→ 文件不创建 | `resolution=reject`、`reason=no_human_approver`、模型收到 `SANDBOX_ESCALATION_REJECTED`、文件不存在 |
| `case3-failclosed`（L2 策略文件缺失） | L2 在 **2 s 内** reject `policy_unavailable`，**不挂死** | `latency_ms=0`、`reason=policy_unavailable`、文件不存在 |
| `case4-timeout`（L2 人为慢 5 s，超时 2 s） | **硬超时端到端成立**：审批在 2 s 量级返回 `reject(timeout)`，整轮正常结束 | `latency_ms=2012`（timer 到期 + 12 ms 收敛/落账）、`exit_code=0`、`timed_out=false`、总耗时 9.8 s（case1 基线 8.73 s，**+1.07 s**）、文件不存在 |

> **关于"文件真实写入"的核验口径**：`tool_result=completed` 只证明命令返回 0，不证明文件落地。
> 因此 `run_e2e.ps1` 支持 `-VerifyPath`，在进程退出后记录 `Test-Path` / `Get-FileHash` / `Get-Content` 三项结果到 `*-meta.json` 的 `verify` 块，
> 并用 `-PreserveDir` 把产物复制进证据目录（`evidence/case1-output/`），避免"产物被清理后无法复核"。
> 本包早先有一次 `t10_allow.txt` 在清理步骤中被删除（属操作失误，非沙箱临时层问题）；现已用可核验方式重跑并保留副本。

## 关键设计（为什么这样接）

- **L2 拿不到参数**（T4 实证：审批请求只有 `agent/toolName/callId/reason/displayReason/signal`），
  所以 **L1 在 `tools/pre-execute` 把 `callId → {tool,args,...}` 写入 `@gov/shared` 进程内登记表**（上限 1,000 条 / TTL 10 min），
  L2 收到审批请求后按 `callId` 回连参数，再用**同一个 judge 内核**裁决。
- **`never` 会让 answerer 根本不被调用**（T4 实证），因此本环境用 `--approval-policy ask`；
  生产可把 `never` 保留为全局杀停。
- **审批 seam 没有内建超时**（T4 实证：不返回会挂死整轮），因此 L2 自带 `GOV_APPROVAL_TIMEOUT_MS`（默认 2,000 ms）硬超时，超时即 reject。
- **L1 只对"确实声明了沙箱升权"的 `require_approval` 转交**（`args.sandbox_permissions` 非空）。
  没有升权就不会产生审批请求，放行等于绕过审批 → 继续 deny（fail-closed）。

## 复现步骤

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目

# 1) 编译 E2E 策略（policy.yaml -tools.yaml -> rules.json）
python harness-v1\policy\compile_json.py `
  --policy harness-v1\spike\m2-approval\policy\e2e-policy.yaml `
  --tools  harness-v1\spike\m2-approval\policy\e2e-tools.yaml `
  --out    harness-v1\spike\m2-approval\policy\e2e-policy.rules.json

# 2) 同步插件到隔离 profile（改过插件后必做）
$n = "harness-v1\spike\m2-approval\dsh-home\profiles\t10-e2e\node_modules\@gov"
foreach ($p in @(@('gov-approval','approval'),@('gov-pre-execute','pre-execute'),@('gov-shared','shared'))) {
  $dst = Join-Path $n $p[1]
  if (Test-Path $dst) { Remove-Item $dst -Recurse -Force }
  Copy-Item -LiteralPath (Join-Path "harness-v1\plugins" $p[0]) -Destination $dst -Recurse
}

# 3) 三个用例（subject 用环境变量传，避免 Windows 命令行吃掉 JSON 引号）
cd harness-v1\spike\m2-approval
$env:GOV_SUBJECT_JSON='{"roles":["reviewer"],"clearance":"internal","tenant_id":"t1","user_id":"u-e2e"}'
powershell -NoProfile -File .\probes\run_e2e.ps1 -TaskFile .\tasks\case1-approve.txt -Out .\evidence\case1-approve `
  -VerifyPath 'C:\Users\ASUS\Desktop\agent开发项目\t10_allow.txt' -PreserveDir .\evidence\case1-output

$env:GOV_SUBJECT_JSON='{"roles":["clerk"],"clearance":"internal","tenant_id":"t1","user_id":"u-e2e"}'
powershell -NoProfile -File .\probes\run_e2e.ps1 -TaskFile .\tasks\case2-reject.txt -Out .\evidence\case2-reject

$env:GOV_SUBJECT_JSON='{"roles":["reviewer"],"clearance":"internal","tenant_id":"t1","user_id":"u-e2e"}'
powershell -NoProfile -File .\probes\run_e2e.ps1 -TaskFile .\tasks\case3-failclosed.txt -Out .\evidence\case3-failclosed `
  -ApprovalPolicyJson 'C:\Users\ASUS\Desktop\agent开发项目\harness-v1\spike\m2-approval\policy\MISSING.rules.json'

# case4：故障注入——L2 人为慢 5 s，2 s 硬超时必须生效且整轮不挂死
powershell -NoProfile -File .\probes\run_e2e.ps1 -TaskFile .\tasks\case4-timeout.txt -Out .\evidence\case4-timeout `
  -ApprovalTestDelayMs 5000 -ApprovalTimeoutMs 2000 `
  -VerifyPath 'C:\Users\ASUS\Desktop\agent开发项目\t10_timeout.txt'

# 5) 把两层审计摄入同一条 hash 链
python .\probes\run_chain_import.py
```

## 环境变量

| 变量 | 层 | 含义 |
|---|---|---|
| `GOV_POLICY_JSON` | L1 | 策略 `rules.json` |
| `GOV_SUBJECT_JSON` | L1 | 主体（roles / clearance / tenant_id / user_id） |
| `GOV_MAX_TOOL_CALLS` | L1 | 每 session 允许执行的工具调用数（0 = 不限） |
| `GOV_DEFER_APPROVAL` | L1 | `1`（默认）才把"声明了升权"的 `require_approval` 交给 L2 |
| `GOV_EXEC_AUDIT_PATH` | L1 | 判定审计 NDJSON |
| `GOV_APPROVAL_POLICY_JSON` | L2 | 缺省回落到 `GOV_POLICY_JSON` |
| `GOV_APPROVAL_AUDIT_PATH` | L2 | 审批审计 NDJSON |
| `GOV_APPROVAL_TIMEOUT_MS` | L2 | 硬超时（默认 2000） |
| `GOV_APPROVAL_TEST_DELAY_MS` | L2 | **仅测试用**：人为延迟以验证超时路径 |

## 测试

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1
node --test plugins/gov-shared/test/registry.test.js `
           plugins/gov-approval/test/decide.test.js `
           plugins/gov-approval/test/plugin.test.js `
           plugins/gov-approval/test/parity.test.js `
           plugins/gov-pre-execute/test/judge.test.js `
           plugins/gov-pre-execute/test/plugin.test.js `
           plugins/gov-pre-execute/test/registry_bridge.test.js
cd ..
python -m pytest harness-v1/tests -q
```

## 已知边界

1. **本 spike 用 `--permission-mode read-only` + `--approval-policy ask`**，只为让沙箱升权必然触发审批；
   生产组合需在 M2 收口时另定（`never` 只作杀停）。
2. **M2 阶段没有人工审批台**：`require_approval` 在 L2 一律 `reject`（`no_human_approver`），
   接人工队列属后续里程碑。
3. `subject` 目前由环境变量注入（单用户实验口径）；多租户身份注入点见 T4 Q3 结论（MCP env 会被清洗，需网关显式注入）。
4. 登记表是**进程内**共享（`globalThis` 单例）；跨进程/跨重启不共享，这也是"审批必须在同进程内裁决"的原因之一。
