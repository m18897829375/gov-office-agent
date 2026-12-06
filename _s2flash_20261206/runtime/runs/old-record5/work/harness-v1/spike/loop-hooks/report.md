# T5 报告：DSH Loop / Hooks 能力验证（5 问 + A 子系统建议）

- 日期：2026-11-23 21:36–21:52（CST）
- 被测版本：安装版 **DSH 0.2.2-rc.5**（`@deepseek-ai/dsh` manifest 实读）
- 引擎：`http://127.0.0.1:6017/v1`，`moe-a3b`（max_model_len 65536）——**真实 GPU 端点，未用 mock**
- 隔离：`harness-v1/spike/loop-hooks/dsh-home`（`DSH_HOME` 覆盖，profile `t5-spike`），未写 `~/.dsh`、未改任何既有 profile
- 运行规模：**11 次 headless 真跑**（E1/E1b/E2/E3/E3b/E4/E5a/E5b/E5c/E5d/E6），单并发，最长 16.07 s（E5b），唯一超时是 E6 主动 kill（10 s）
- 边界：未改 `workspace/pacer`（无 `.py` 变动）、`entry`、`tasks`、`agent-eval-v1`、`compliance-v1`、`experiment-log.md`；Pacer 耐久跑全程健康（`engine_ok=true`，`soak_ok` 679→687，`soak_skipped` 保持 257，`storm_ok=2`）；每次跑前后 `num_requests_running/waiting = 0`

---

## 0. 五问一句话结论

| # | 问题 | 一句话结论 |
|---|---|---|
| Q1 | 触发点：Codex/Claude hooks 是否触发、有哪些事件、顺序 | **hooks 桥在本安装版里根本不可用**：`dsh-hooks-codex` / `dsh-hooks-claude-code` 未随发行版安装，profile 挂载它们只得到 `ERR_MODULE_NOT_FOUND`；**真实可用的是 tools 执行管线四事件**（`tools/pre-execute → tools/execute → tools/post-execute → tools/result`），每调用恰好各一次，顺序固定 |
| Q2 | 拦截能力：能否否决、模型看到什么、与审批拒绝的区别 | **能在 `tools/pre-execute` 确定性否决**（`deny` 返回原因 + 结构化错误）或**取消**（`cancel`）；被拒调用**不进入 dispatch**（`tools/execute` 不触发），模型看到的是一条**普通工具错误**（`Error: <reason>`，`info.name/code` 可带），**turn 不终止**；**两条路径的模型行为不同**——`deny` 实测**只有 1 次调用、未重试**，直接收尾（`evidence/e3_deny/`）；`cancel` 实测**同一调用重复 3 次、3 次都被中止**后才收尾（`evidence/e3b_cancel/`）；与审批拒绝（T4：`SANDBOX_ESCALATION_REJECTED`）是两条不同路径 |
| Q3 | 可见字段：hook 能拿到什么，和审批比 | **拿到完整参数**（`exec.arguments` 原值，实测含 `command`/`workdir` 全文）、`callId`/`rootCallId`、`signal`、`agent` 对象、`session.id`；**审批请求拿不到参数**（T4 结论），所以"参数级策略"只能落在这一层或网关层 |
| Q4 | 预算能力：原生 max steps / 并行 / token 预算 | **并行有原生开关**：`agent-loop.maxParallelToolCalls`（默认 10，`1`=串行，可热改）；实测 `read` 两调用 cap=10 时**交错执行**、cap=1 时**严格串行**；但 `pwsh` 未声明 `isConcurrencySafe` → **永远独占**，所以改 cap 对它无效。**没有原生 max steps / token 预算**；用 pre-execute 计数做"工具调用预算"可行（E4 实测第 2 次被拒），但**不能终止 turn**（需外部终止）；预算拒绝走的是 `deny` 路径，实测**未触发重试**（`evidence/e4_budget/`：第 2 次被拒后模型直接收尾） |
| Q5 | 取消/中断语义 | 外部 kill（terminate）时**进程内收不到 abort**：`--json` 只有 `tool_call` 无 `tool_result`，session JSONL 末条停在 `tool/call`（seq 14）→ 恢复必须按 `TOOL_OUTCOME_UNKNOWN` 处理；优雅取消路径见文档（`agent.cancel()` → 未派发调用得 `ABORTED_BEFORE_DISPATCH`），pre-execute 返回 `cancel` 实测得到 `AbortError/ABORTED_BEFORE_DISPATCH` |

---

## 1. Q1：hooks 桥不可用，真实拦截点是 tools 管线

### 1.1 实测（E1 / E1b）

| 用例 | profile 补丁 | 结果 | 证据 |
|---|---|---|---|
| E1 | 挂 `@deepseek-ai/dsh-hooks-codex` | `dsh: warning: 1 entry did not activate` + `ERR_MODULE_NOT_FOUND: Cannot find package '@deepseek-ai/dsh-hooks-codex'`；**进程继续跑完（exit 0，11 个事件，工具调用成功）** | `evidence/e1_hooks_codex/` |
| E1b | 挂 `@deepseek-ai/dsh-hooks-claude-code` | 同上，`ERR_MODULE_NOT_FOUND` | `evidence/e1b_hooks_claude/` |

补充取证（`probes/list_asar.js`、`scan_base_rows.js`）：

- 安装版 `@deepseek-ai` 共 **338 个包**，与 hook/loop/timeout 相关的只有 `dsh-agent-loop`、`dsh-tool-call-timeout-policy`、`dsh-repeat-tool-reminder`、`dsh-sandbox*`、`dsh-user-approval`、`dsh-permission-presets`、`dsh-timeout`——**没有 `dsh-hooks-*`**。
- `dsh-base` 基础 bundle 里也没有 hooks 行；`packages.md` 把两个 hooks 桥列在 **experimental 组**（即"可加载但未随发行版安装"）。

**治理含义（重要）**：profile 里一个必需的策略插件**加载失败只 warning、不 fail-closed**。生产 profile 必须在启动前做"必需插件全部激活"断言，否则会以为策略生效、实际没挂上。

### 1.2 真实可用的拦截面（源码级，`dsh-tools` rc.5）

`dsh-tools/src/events.ts` 定义四个事件，`tools/pre-execute` 模式为 waterfall：

```
tools/pre-execute   allow/deny/cancel/ask 决定是否派发（next() = allow）
tools/execute       around-dispatch：超时/重试/指标包装（只能换 signal）
tools/post-execute  接受/替换/阻断结果（可带 feedback）
tools/result        只读观察最终结果
```

另有 `ctx.tools.guard(fn)`：单调同步守卫，返回原因即拒绝，排在 pre-execute 之后、**后来的 listener 无法把它翻回允许**（本文只做文档级认定，未单独实测）。

### 1.3 实测顺序与次数（E2，allow 模式）

```
plugin-mounted
tools/pre-execute   seq=1  pwsh  callId=chatcmpl-tool-ad1b…
tools/execute       pwsh
tools/post-execute  pwsh  isError=false  content=[{type:"text",text:"ok-1\r\n"}]
tools/result        pwsh  isError=false
```

单次调用 = 四条记录，顺序固定；`--json` 同步给出 `tool_call` → `tool_result`。证据：`evidence/e2_allow/`、`evidence/loop-probe.ndjson`。

---

## 2. Q2：能拦截，但拦不住"turn 继续"

### 2.1 deny（E3）

| 观测 | 值 |
|---|---|
| `tools/pre-execute` 返回值 | `{kind:"deny", reason:"gov-probe: denied by loop probe", info:{name:"GovPolicyDenied", code:"POLICY_DENIED"}}` |
| `tools/execute` | **未触发**（拒绝发生在派发前） |
| `tools/post-execute` / `tools/result` | **仍触发**，`isError=true` |
| 模型看到 | `Error: gov-probe: denied by loop probe`，`--json` 的 `tool_result.error = {name:"GovPolicyDenied", code:"POLICY_DENIED"}` |
| turn | **继续**：进入 step 2，模型正常给出最终文本，`turn_end.reason.kind="completed"` |
| 模型重试行为 | **未重试**：全程只有 1 次 `tool_call` + 1 次 `tool_result`，随后直接给出最终文本（`evidence/e3_deny/e3-events.jsonl`） |

### 2.2 cancel（E3b）

`{kind:"cancel"}` → 模型侧得到 `Error: tool call aborted before dispatch`（`AbortError` / `ABORTED_BEFORE_DISPATCH`），**turn 仍继续**。

**该路径的模型行为（与 `deny` 不同）**：实测模型**重复发起同一调用 3 次**（3 对 `tool_call`/`tool_result`，共 19 事件，**3 次结果全部是 `ABORTED_BEFORE_DISPATCH`**），第 3 次后给出收尾文本 "The repeated tool call attempts have been aborted due to system constraints…"。证据：`evidence/e3b_cancel/e3b-events.jsonl`。

> 口径说明：3 次这个数字与 DSH `repeat-tool-reminder`（默认阈值 `[3,5,8]`）一致，但**因果未单独验证**（未做"关掉该插件再跑"的对照），只能写"观测次数一致"，不能断言"由它触发中止"。

### 2.3 与审批拒绝的区别（对照 T4）

| 维度 | pre-execute deny（本 spike） | 审批 reject（T4 E3） |
|---|---|---|
| 触发层 | tools 管线，执行前 | 沙箱升权请求，dispatch 前 |
| 模型看到 | `Error: <自定义 reason>` + `info.code` 自定义 | `SANDBOX_ESCALATION_REJECTED`（固定语义） |
| 能否带参数级判断 | **能**（参数在手上） | 不能（请求里没有参数） |
| turn 终止 | 不终止 | 不终止 |
| 适用 | 业务工具策略、预算、参数规则 | DSH 原生工具升权（沙箱档位） |

**结论**：pre-execute 是"**确定性策略执行点**"，不是"任务终止器"。要终止任务必须有第二个机制（删工具/收回工具集、`agent.cancel()`、或上层编排判 deny 次数后收工）。

---

## 3. Q3：可见字段（对比审批）

实测 `exec` 的键（E2/E3 记录）：

```
["token","callId","rootCallId","name","signal","agent","toolSet",
 "deferContext","concludeTurn","arguments"]
```

| 字段 | pre-execute | 审批请求（T4） |
|---|---|---|
| 工具名 | ✅ `name` | ✅ `toolName` |
| **完整参数** | ✅ `arguments`（原值，含 `command`、`workdir`） | ❌ 无 |
| callId / 根调用 | ✅ `callId`、`rootCallId` | ✅ `callId` |
| 取消信号 | ✅ `signal` | ✅ `signal` |
| 会话 id | ✅ `agent.session.id` | ✅ |
| agent 对象 | ✅ 含 `model`/`session`/`systemPrompt` 等 | ✅ |
| 用户 / 租户 / 密级 | ❌ 无 | ❌ 无 |
| cwd | ❌（`agent.session` 无 cwd 属性） | ❌ |

**含义**：参数级策略（密级、路径白名单、命令注入校验）**只能**落在 pre-execute 或 M1 网关；身份仍需外部绑定（session → subject 表）。

---

## 4. Q4：预算能力

### 4.1 并行：原生 cap 有效，但受工具声明约束

`dsh-agent-loop` 的 `maxParallelToolCalls`：默认 10，`1` 选串行，**可热改（下一批生效）**。实测两次对照（同一任务：同一条消息里两个 `read`）：

| 用例 | cap | probe 记录的时间序 | 结论 |
|---|---:|---|---|
| E5c | 10 | `pre1 exec1 pre2 exec2 post1 result1 post2 result2` | **交错 = 并行** |
| E5d | 1 | `pre1 exec1 post1 result1 pre2 exec2 post2 result2` | **屏障 = 串行** |

`pwsh` 对照（E5a/E5b）两者**看不出差别**，原因是 `pwsh` 未声明 `isConcurrencySafe`（源码扫描：`dsh-tool-fs` / `dsh-tool-fs-search` / `dsh-tool-web` 声明 `() => true`；`dsh-tool-pwsh` 无声明 → 独占）。

**结论**：并行上限 = `min(maxParallelToolCalls, 本批并发安全工具数)`；任何"多写命令并行"必须显式声明并发安全，否则一律串行（对政务反而是安全默认）。

### 4.2 步数 / token 预算：无原生开关

- `dsh-agent-loop` 的 config 只有 `agents[]`、`maxParallelToolCalls` 等；**没有 max steps / token budget** 字段（README 与 base patch 均未见）。
- `dsh-token-meter` 只做计量（replay-aware token measurement），不拦截。
- `dsh-repeat-tool-reminder` 是**建议型**护栏（3/5/8 次提醒），明确"never blocks"。
- 可实现路径：pre-execute 计数 → 超限 deny（E4 已实测：第 2 次工具调用被拒 `BUDGET_EXCEEDED`，模型优雅收尾）；**若要"超预算即结束任务"**，需要 `agent.cancel()` 或上层编排判定，不能在 pre-execute 单独完成。

---

## 5. Q5：取消 / 中断语义

### 5.1 外部 kill（E6，10 s 超时主动杀）

| 观测 | 值 |
|---|---|
| `--json` | 只有 `session/turn_start/step_start/tool_call` 四条，**无 tool_result** |
| probe 日志 | `plugin-mounted → pre-execute → execute`，**无 abort 事件**（`signalAborted=false` 之后进程被杀） |
| session JSONL | 末条 `tool/call`（seq=14），无 result |
| 恢复语义 | 按 `dsh-agent-loop` 文档：有 call 无 result → **`TOOL_OUTCOME_UNKNOWN`**；恢复时不得自动重试不确定副作用的调用 |

### 5.2 优雅取消（文档级）

`agent.cancel()` 会中止当前活动；**未派发**的模型调用被补成 `tool/call` + `ABORTED_BEFORE_DISPATCH`；请求无 call 记录 → `TOOL_NOT_STARTED`。pre-execute 的 `cancel` 实测正是这条路径（E3b）。

---

## 6. 开源/插件候选（用户规则：先查再动手）

本机插件目录 `C:\Users\ASUS\.dsh\cache\dsh-find-plugin\registry.json`（`awesome-dsh-plugin 2026-10-01`，4,412 条）里与本任务相关的候选：

| 候选 | ★ | 与本任务的关系 | 缺口 | 结论 |
|---|---:|---|---|---|
| `dsh-permission-rules` | 118 | **最接近**：Claude Code 风格的有序 allow/deny/ask YAML，按工具名匹配 | 无租户/密级、无参数摘要绑定、无审计 hash 链、无幂等；能力声明含 `dynamic-code`，离线审计成本高 | **不采用**（可作 M2 策略语法参考）；118★ 远低于 5,000 阈值，**不触发强制对比实验** |
| `dsh-memento` | 139 | 可审计、审批门控的跨会话记忆 | 解决 C/F 的一部分，不是 loop 拦截 | 不采用（归 C 参考） |
| `dsh-cost-meter` | 373 | 会话/日预算与用量百分比 | 展示型，不是执行前拦截 | 不采用（归 N 参考） |
| `dsh-secure-audit` | 85 | 只读合规插件：注入检测 + 中文 PII | 不是策略执行点 | 不采用（归 I/M 参考） |
| Codex/Claude hooks 移植类插件 | — | 目录内未见把 hooks.json 桥到 DSH tools 管线的条目 | — | 无 |

**判定**：没有"全部能力符合"的现成实现；最高相关候选 118★，**未达强制对比实验阈值**。

---

## 7. A 子系统建议：三层组合，hooks 路线放弃

| 层 | 落点 | 能覆盖 | 缺什么 | 代价 |
|---|---|---|---|---|
| **L1 进程内策略执行**（新） | 自研 Cordis 插件：`tools/pre-execute` + `ctx.tools.guard` | 参数级 allow/deny、工具调用预算、`cancel`；**拿得到完整参数**；零网络跳数 | 不能终止 turn；身份需外部绑定 | 约 80–120 行插件 + 策略客户端；需 2 s 硬超时 fail-closed |
| **L2 审批终端裁决**（T4 已证） | `dsh-user-approval` 的 `approval/request` answerer | DSH 原生工具升权；fail-closed | 无参数、无身份；无内建超时会挂死 | 60 行 + 超时包装 |
| **L3 网关前置闸门**（M1 已有） | `gov_harness.gateway` | MCP 业务工具的参数/密级/幂等/egress/事实核对 | 管不到 DSH 原生工具 | 已交付 |

**建议**：
1. **放弃 hooks 桥路线**——本发行版不提供，安装外部包会引入离线部署与 RC 契约风险；等价能力由 L1 插件直接实现。
2. **L1 与 L2 共用同一份策略源**（M1 `policy.yaml` + 指纹），避免两套规则漂移。
3. **终止语义**：策略层只做"拒绝/取消"，终止由编排层（M6 API 网关/任务服务）按 deny 计数与预算裁决；`blocked` 仍只用于审批 expired 与 verify 失败（与 E135 裁决一致）。
4. **生产 preflight**：启动时断言"必需插件全部激活"（E1 证明缺失插件只 warning），并把 `maxParallelToolCalls` 显式写进 profile（不依赖默认 10）。

**对 M1 契约的影响**：
- 不新增 `ToolSpec` 字段；L1 的判定输入是 `ToolSpec` 已有的 `side_effect/network/max_clearance/timeout_ms`；
- 审计建议增加一个来源字段 `exec_layer = gateway|pre_execute|approval`，否则三层的拒绝记录无法区分；
- `TrajectoryRecord` 的 `protocol` 需要容纳 `native`（DSH 原生工具，非 MCP/Skill/Plugin）。

---

## 8. 复现命令

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1\spike\loop-hooks

# E1 hooks 桥是否可用（期望 ERR_MODULE_NOT_FOUND，但进程仍跑完）
powershell -NoProfile -ExecutionPolicy Bypass -File .\probes\run_probe.ps1 `
  -TaskFile .\probes\task-one-call.txt -Out .\evidence\e1_hooks_codex\e1 `
  -Patch "$PWD\probes\patch-hooks-codex.yml" -Mode allow -TimeoutSec 60

# E2 基线（四事件顺序）
... -Patch "$PWD\probes\patch-loop.yml" -Mode allow

# E3 deny / E3b cancel / E4 budget(max=1)
... -Patch "$PWD\probes\patch-loop.yml" -Mode deny
... -Patch "$PWD\probes\patch-loop.yml" -Mode cancel
... -TaskFile .\probes\task-two-calls.txt -Patch "$PWD\probes\patch-loop.yml" -Mode budget -Max 1

# E5 并行 cap 对照（read 工具并发安全）
... -TaskFile .\probes\task-two-reads.txt -Patch "$PWD\probes\patch-loop-fs.yml"          -Mode allow
... -TaskFile .\probes\task-two-reads.txt -Patch "$PWD\probes\patch-loop-fs-maxpar1.yml"  -Mode allow

# E6 中途 kill（期望 exit=-1、无 tool_result）
... -TaskFile .\probes\task-long-call.txt -Patch "$PWD\probes\patch-loop.yml" -Mode allow -TimeoutSec 10
```

前置条件：6017 隧道通、`pacer/evidence/durability/durability.state.json` 的 `engine_ok=true`、`num_requests_waiting=0`。

---

## 9. 不确定项（必须明说）

1. **hooks 桥"不可用"仅限本安装版**：若从 npm 安装 `@deepseek-ai/dsh-hooks-codex`，可能可用；本任务按约束**未安装任何包**，故"装后是否可用"未验证。
2. `ctx.tools.guard()` 的单调拒绝只有源码/文档证据，**未单独实测**（pre-execute deny 已证明同一位置可拒绝）。
3. **maxParallelToolCalls 的"热改"未实测**（两次对照是不同进程启动时配置），文档声称下一批生效。
4. **step/token 预算的终止**未做端到端实测：只证明了 pre-execute 层可以拒绝，终止需 `agent.cancel()` 或编排层，二者都未跑。
5. 并发测试只用了 `read`（并发安全）；其它并发安全工具的 `isConcurrencySafe` 行为未逐一验证。
6. `--json` 无时间戳（T4 结论）本任务复用其结论，未重新统计；probe 日志的时间戳来自我们插件，可作替代。