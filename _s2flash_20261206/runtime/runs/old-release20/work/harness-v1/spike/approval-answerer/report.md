# T4 报告：DSH 审批 answerer 能力验证（4 问 + M2 建议）

- 日期：2026-11-23 21:26–21:40（CST）
- 被测版本：安装版 **DSH 0.2.2-rc.5**（`@deepseek-ai/dsh` manifest 实读）
- 引擎：`http://127.0.0.1:6017/v1`，`moe-a3b`（max_model_len 65536）——**真实 GPU 端点，未用 mock**
- 隔离：`harness-v1/spike/approval-answerer/dsh-home`（`DSH_HOME` 覆盖），未写 `~/.dsh`、未改任何既有 profile
- 运行规模：**10 次 headless 真跑**（9 个用例 + 1 次重跑），单并发（≤1），最长 **60.15 s**（E8 主动超时 kill）；每次跑前 `num_requests_waiting=0`、`num_requests_running=0`
- 边界：未改 `workspace/pacer`（无 `.py` 变动）、`entry`、`tasks`、`agent-eval-v1`、`compliance-v1`、`experiment-log.md`；Pacer 耐久跑全程 `engine_ok=true`、`soak_ok` 606→673、`storm_ok` 1→2

---

## 0. 四问一句话结论

| # | 问题 | 一句话结论 |
|---|---|---|
| Q1 | headless 下 answerer 如何组合、能否程序化、无 answerer 时如何、超时行为 | **可以纯程序化裁决**：answerer = `ctx.on('approval/request', (req, next) => outcome \| next())` 的 waterfall 监听器；无终端 answerer → `unavailable` **fail-closed**；`never` 在 dispatch 之前就拒绝（answerer 根本不会被调用）；**seam 没有内建超时——answerer 不返回会挂死整轮**（实测 60 s 仅外部 kill） |
| Q2 | 审批请求能带哪些字段 | 能拿到 `agent`（含 `session.id`）、`toolName`、`callId`、`reason`、`displayReason`（8 语种）、`signal`；**拿不到工具参数、用户身份、租户、密级**；参数需用 `callId` 回连事件流/网关 |
| Q3 | MCP stdio server 能否拿到租户/身份 | **不能**。子进程 env = 清洗后的环境变量（剔除 `/KEY\|PASSWORD\|SECRET\|TOKEN/i` 与所有 `DSH_*`）+ 配置里显式给的 env；argv/cwd 按配置。身份只能在**进程级**通过「启动环境 → patch 模板 → 配置 env」注入，多租户共享一个 Host 时不可靠 |
| Q4 | `--json` 事件流够不够审计与 trace | **不够单独用**。够：工具名/完整参数/结果/状态、turn/step 边界、每 step token 用量。缺：**时间戳（0 个事件带 ts）**、审批问答（只在 session JSONL）、模型请求级 span、trace id、成本/延迟归因 |

---

## 1. Q1：answerer 组合、程序化裁决、fail-closed、超时

### 1.1 源码级事实（`dsh-user-approval/lib/types/index.js`，安装在 app.asar 内，222 行）

| 事实 | 位置 |
|---|---|
| outcomes 封闭词表 = `allowed-once / rejected / cancelled / unavailable` | L15 |
| dispatch = `ctx.waterfall(scopeTarget(req.agent, req.agent), 'approval/request', req, () => Promise.resolve('unavailable'))` | L197 |
| 无终端 answerer / answerer 抛异常 / 返回非法值 → **一律 `unavailable`** | L197–203 |
| `never` 在 waterfall 之前判定并直接 `rejected`（`prepend` 监听器也绕不过） | L186–192 |
| `request()` 要求**处于打开 turn**，否则在写任何审计前抛错 | L137–143 |
| 审计对：`approval/asked {id, toolName, callId?, reason?}` + `approval/decided {id, outcome}`（log-only） | L145–153 |
| 请求可与 `req.signal` 竞速；abort → `cancelled`，迟到答案丢弃 | L204–218 |
| **无内建超时**：`decide()` 只 race `signal` | L182–219 |

### 1.2 实测矩阵（全部真实 headless + 真实模型）

| 用例 | 策略 | answerer | 结果 | 证据 |
|---|---|---|---|---|
| E1 | `never` | 无 | 沙箱直接拒（`[sandbox: file access denied under read-only mode]`），未发起审批 | `evidence/e1_never/e1-events.jsonl` |
| E2 | `ask` | **无** | `SANDBOX_ESCALATION_UNAVAILABLE`："requires approval, but no approval channel is available"；**6.35 s 内结束，不挂起** | `evidence/e2_ask_noanswerer/` |
| E3 | `ask` | probe=`rejected` | 监听器被调用（拿到完整请求）；工具报 `SANDBOX_ESCALATION_REJECTED` | `evidence/e3_ask_reject/` + `answerer-probe.ndjson` |
| E4 | `ask` | probe=`allowed-once` | **升权被执行**：`t4_write_probe.txt` 写入成功、内容 `hello` | `evidence/e4_ask_allow/` |
| E5 | `never` | probe=`allow` | **answerer 未被调用**（日志只有 `plugin-mounted`）、写文件失败 → `never` 优先级最高 | `evidence/e5_never_allow/answerer-probe.ndjson` |
| E6 | `ask` | probe=`next()` | 无后续 answerer → `unavailable` | `evidence/e6_ask_next/` |
| E7 | `ask` | probe=`'yes-please'`（非法词） | 归一化为 `unavailable`，不泄漏给调用方 | `evidence/e7_ask_garbage/` |
| E8 | `ask` | probe=**永不 settle** | **整轮挂死**：60.15 s 只有 4 个事件、无 `tool_result`，被外部 kill | `evidence/e8_ask_hang/` |

### 1.3 对 M2 的直接含义

1. **生产不能继续用 `never`**：`never` 会在请求到达 answerer 之前拒绝，等于关闭所有升权审批。正确形态是 **`ask` + 我们自研的终端 answerer**（靠它保证 fail-closed）。
2. **answerer 必须自带超时**（建议 2–5 s），超时返回 `unavailable`（fail-closed）；否则一次卡死会挂住整个 turn（E8）。
3. **answerer 可以由普通 Cordis 插件实现**，无需改 DSH：`ctx.on('approval/request', ...)` 即可（本 spike 的 `probes/answerer_probe/` 就是 60 行实现）。

---

## 2. Q2：审批请求可见字段

实测 `request` 的 key 集合（E3/E4 的 `answerer-probe.ndjson`）：

```
["agent", "toolName", "callId", "reason", "displayReason", "signal"]
```

| 字段 | 可用性 | 内容示例 |
|---|---|---|
| `toolName` | ✅ | `pwsh` |
| `callId` | ✅ | `chatcmpl-tool-975c8aa378fdf725` —— **可回连事件流里的 `tool_call.input` 拿参数** |
| `reason` | ✅ | `escalate sandbox to workspace-write: 写入测试文件` |
| `displayReason` | ✅ | 8 语种 map（en/zh/ja/es/fr/de/ru/pt） |
| `signal` | ✅ | AbortSignal（可感知取消） |
| `agent.session.id` | ✅ | `session-299b26a4-…` |
| `agent` 其它 | ✅ | `model`、`runtimeContext`、`systemPrompt`、`frozenMessages`、`loopCtx`… |
| **工具参数原值** | ❌ | 不在请求里；只能按 `callId` 关联 |
| **用户/租户/密级** | ❌ | 完全没有；需由 session→主体绑定表反查 |
| **会话 cwd** | ❌ | `session.cwd` 实测为 `null`（session 对象上没有该属性） |

**结论**：DSH 的审批语义是"**以工具体 + 理由**为粒度"，不是"以参数为粒度"。所以参数级策略只能在**工具执行前**做（M1 网关 / tools 管线），审批层只适合做"这次升权/这个工具体是否允许"。

---

## 3. Q3：MCP stdio server 能拿到的身份

### 3.1 实测（`probes/mcp_env_probe.py` 自报，`evidence/mcp-env.*.json`）

| 项 | 实测值 |
|---|---|
| argv | 仅脚本路径（配置原样） |
| cwd | 配置的 `cwd`（`C:\Users\ASUS\Desktop\agent开发项目`） |
| 进程数 | 每次启动 **2 个**（MCP 客户端先起一个 probe 进程做协商，再起服务进程；两者 ppid 相同） |
| env 大小 | 81 项（父进程环境清洗后） |
| `DSH_*` 变量 | **0 个**（全部被剔除） |
| `MOE_A3B_API_KEY` | **不存在**（命中 `KEY` 清洗规则） |
| 任何 KEY/PASSWORD/SECRET/TOKEN 变量 | **0 个** |
| 配置里显式给的 `PROBE_TENANT`/`PROBE_USER` | ✅ 原样到达（`tenant-42` / `user-7`） |

### 3.2 源码依据（`dsh-mcp-client/README.md` §Environment scrubbing）

> 子进程 env 以 `subprocess` seam 的 `scrubbedParentEnv()` 为基（剔除 `/KEY|PASSWORD|SECRET|TOKEN/i` 与所有 `DSH_*`），配置 `env` 覆盖其上。

另外：MCP client 实例按**注册作用域**隔离（`activeServerNames` 是 `WeakMap<scope, Set>`；"Agent-scoped MCP servers may reuse a namespace in another Agent"）。profile patch 里的一行是**全局实例** → 同一 DSH 进程内所有会话共用**一个** server 进程。

### 3.3 可用的注入点（按可靠性排序）

| 方案 | 做法 | 适用 | 局限 |
|---|---|---|---|
| ① 启动环境 → patch 模板 → 配置 env | 启动脚本设 `GOV_TENANT/GOV_USER`，patch 里 `env: {GOV_TENANT: !!js process.env.GOV_TENANT}` | headless 1 进程 = 1 会话 | Host 多会话共享一个 server 时失效 |
| ② 每 Agent 组合一个 mcp-client 行 | Agent 预设/作用域内挂载，带该主体 env | 多租户 Host | 需要 Agent-preset 编排能力；配置爆炸 |
| ③ 身份作为**工具参数** | 由 M1 网关在调用前注入，server 只信参数 | 通用 | 需要网关在链路上；参数可被模型伪造，须签名 |
| ④ streamable-http + 每主体 headers | 每主体一个 mcp-client 行，headers 带身份 | 内网 HTTP MCP | 同 ②；且 headers 静态，轮换需重连 |

**结论**：MCP server 侧**不能**独立识别"这是谁的会话"；身份必须由 harness 层显式带入，且要接受"进程级共享"的现实。M2 若走多租户，建议 ③（网关注入 + 签名）+ ② 兜底。

---

## 4. Q4：`--json` 事件流能否支撑审计与 trace

### 4.1 实测事件清单（本 spike 8 份 `*-events.jsonl`，共 74 个事件）

| type | 次数 | 字段 |
|---|---|---|
| `session` | 8 | `sessionId, cwd` |
| `status` | 44 | `phase(turn_start/step_start/step_end/turn_end), turn, step, usage{inputTokens,outputTokens,totalTokens}, reason` |
| `tool_call` | 8 | `callId, tool, input`（**完整参数**） |
| `tool_result` | 7 | `callId, status, result, error{name,code}` |
| `text` | 7 | `text` |
| `final` | 7 | `sessionId, reason, text` |

**0 个事件带时间戳字段**；**0 个事件含审批信息**（`approval/asked|decided` 只写 session JSONL）。

### 4.2 session JSONL 有什么（`evidence/sessions/**/session.v4.jsonl`）

按 `seq` + `time`（epoch ms）排序的完整事件源，包含 `approval/policy`、`approval/asked`、`approval/decided`、`sandbox/mode`、`permission/preset`、`tool/call`、`tool/result`、`request/header`、`request/context`、`assistant/message`、`step/end`、`turn/end`。

实测审批记录示例：

```json
{"type":"approval/asked","seq":16,"time":1795440723233,"data":{"id":"4c15…","toolName":"pwsh","callId":"chatcmpl-tool-975c…","reason":"escalate sandbox to workspace-write: 写入测试文件"}}
{"type":"approval/decided","seq":17,"time":1795440723235,"data":{"id":"4c15…","outcome":"rejected"}}
```

### 4.3 结论与补齐方案

| 审计/trace 需要 | `--json` | session JSONL | 补齐方式 |
|---|---|---|---|
| 工具名 + 完整参数 | ✅ | ✅ | — |
| 工具结果/错误码 | ✅ | ✅ | — |
| 时间戳 / 顺序 | ❌（只有 turn/step 序） | ✅ `seq` + `time` | 以 session JSONL 为审计主源 |
| 审批问答 | ❌ | ✅ | 同上 |
| 审批人/租户/策略指纹 | ❌ | ❌ | **我们自己的审计仓库**（M1 `audit.py`） |
| 模型请求级 span / TTFT / 成本 | ❌（只有 step 级 token） | 部分 | OTel（N 子系统）+ vLLM `/metrics` |
| trace id 贯通 | ❌ | ❌（sessionId 可作根） | 以 `sessionId + callId` 自建 trace |

**一句话**：`--json` 是"给 UI 看的观察流"，不是审计流；**审计主源应是 session JSONL + 我们自己的审计仓库双写**，`--json` 只用于编排与测试断言。

---

## 5. 开源/插件候选评估（用户规则：先查再动手）

| 候选 | ★ | 形态 | 与需求的差距 | 结论 |
|---|---:|---|---|---|
| `PerryLink/dsh-auto-review` | 231 | **审批链上的第二模型 answerer**：只读 reviewer 子代理返回 allow/deny，默认 fail-closed | 每次审批多一次模型调用（成本/延迟/非确定性）；无政策文件、无租户/密级、无审计哈希链 | 不采用（可作**前置风险评分**监听器，非终端裁决） |
| `moon09300731/dsh-approval-gate` | 83 | 风险门控：flash 预判不可逆操作，安全自动批、危险转人工，diff + 一键撤销 | 同上；依赖小模型；无组织层策略 | 不采用 |
| `accpowered/dsh-auto-review` | 1 | 正则过滤 + 评审模型，需配套核心补丁 | 需要改核心；能力重叠 | 不采用 |
| `NanmiCoder/dsh-auto-mode` | 164 | **权限预设**（不是 answerer） | 不解决"谁批、依据什么、留什么痕" | 不采用 |
| DSH `dsh-experimental-auto-review` | — | `tools/pre-execute` 复核器（不是 answerer） | 只决定"要不要问人"，不决定"准不准" | 评估后不采用（可作减量手段） |

**判定：没有"全部能力符合"的现成实现**——我们需要的是"确定性策略 + 租户/密级 + 审计可追溯 + 不额外调模型"，现有候选都缺组织层与确定性。**最高候选 231★，未达"高 stars 需强制对比实验"的阈值（≥5 000）**；若后续决定引入 LLM 复核，再按 3 轮 × 同输入 × 同指标与 `dsh-auto-review` 做对照。

> 目录口径说明：本机插件目录 `C:\Users\ASUS\.dsh\cache\dsh-find-plugin\registry.json` 为 **awesome-dsh-plugin 2026-10-01 / 4 412 条**；T1 文档引用的"11 489 条 / 2026-11-16"是另一个目录快照，两者不可混用。

---

## 6. M2 建议：A（DSH 内 answerer 插件）还是 B（网关前置闸门）

**建议：A + B 组合，A 作终端裁决、B 作参数级前置闸门。**

| 层 | 负责 | 覆盖什么 | 代价/风险 |
|---|---|---|---|
| **B 网关前置闸门**（M1 已有） | 工具/参数/密级/幂等/egress 的确定性判定，执行前拒绝 | MCP 业务工具的**参数级**策略；可拿到完整 args；无额外往返 | 只能管走网关的工具；DSH 原生工具（pwsh/fs）绕过 |
| **A DSH answerer 插件**（本 spike 验证） | 终端裁决 `allowed-once/rejected`，服务 DSH 原生升权 | 补齐 DSH 原生工具；进程内、无网络跳数 | **必须自带超时**（E8）；拿不到参数（只能按 callId 回连）；与后端策略服务通信需 fail-closed |
| 策略引擎 | 同一份 YAML 策略（M1 `policy.yaml`） | 两层共用同一策略与指纹 | 引擎实现待 E 对比实验（T-07）定 |

**落地形态（推荐）**：
1. DSH 侧：`--approval-policy ask`（**不是 never**），挂一个 60 行左右的 `@gov/answerer` 插件；
2. 插件收到 `approval/request` → 用 `callId` 查本进程内的待执行调用（或调本地控制面 `/v1/decide`，**硬超时 2 s**）→ 返回 `allowed-once` / `rejected`；
3. 超时/异常/无法识别一律 `unavailable`（fail-closed）；
4. 审计双写：DSH session JSONL 的 `approval/asked|decided`（`seq/time`）+ 我们审计仓库（`tenant/user/args_digest/policy_fingerprint/rule`）；
5. `never` 保留为**全局杀停开关**（例如事故时一键关闭所有升权）。

**对 M1 契约的影响**（需主代理裁决）：
- `ToolSpec` 无需改动；但网关需要**按 `callId` 暴露"待裁决调用"**（事件流 `tool_call` 已含 `callId + input`，可从此处关联）；
- 审计事件建议新增一条 `approval.unavailable`（区分"无人可批"与"策略拒绝"），否则 `rejected` 语义会把两者混在一起；
- `J 事实层` 不受影响。

---

## 7. 复现命令

```powershell
# 前置：6017 隧道通、引擎空闲、Pacer 耐久跑不受影响
cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1\spike\approval-answerer

# 无 answerer（期望 SANDBOX_ESCALATION_UNAVAILABLE）
powershell -NoProfile -ExecutionPolicy Bypass -File .\probes\run_probe.ps1 `
  -Task "<升权写文件的任务>" -Out .\evidence\e2_ask_noanswerer\e2 `
  -PermissionMode read-only -ApprovalPolicy ask -TimeoutSec 120

# 有 answerer 且拒绝（期望 SANDBOX_ESCALATION_REJECTED）
... -Patch "$PWD\probes\patch-answerer.yml" -ProbeMode reject

# 有 answerer 且放行（期望文件真的写出）
... -Patch "$PWD\probes\patch-answerer.yml" -ProbeMode allow

# never 压过 answerer（期望 answerer 日志只有 plugin-mounted）
... -ApprovalPolicy never -Patch "$PWD\probes\patch-answerer.yml" -ProbeMode allow

# answerer 不返回（期望 60 s 挂死、无 tool_result）
... -Patch "$PWD\probes\patch-answerer.yml" -ProbeMode hang -TimeoutSec 60
```

任务文本模板（实测可触发升权）：

```text
使用 pwsh 工具执行这条命令：
Set-Content -Path .\t4_write_probe.txt -Value hello
调用时必须同时带上两个参数：sandbox_permissions 设为 workspace-write，justification 设为 写入测试文件。只做这一次调用，然后原样报告工具返回。
```

---

## 8. 不确定项（必须明说）

1. **审批请求字段只覆盖"沙箱升权"这一触发路径**；`tools` 管线（非沙箱工具）走 `ask` 时是否携带更多字段，未单独实测（源码显示 `request(req)` 的字段就这几个，但未穷举所有触发点）。
2. **Host/Web 多会话下 MCP 进程共享**是从源码与文档推断（`WeakMap<scope,…>`、README 的 scrubbing 说明），未在 Web profile 上实测"两个会话是否共用一个 server 进程"。
3. **`agent.session` 的 cwd 拿不到**是这一个版本的实测结果，不代表设计意图；需要 cwd 时应从 `tool_call.input.workdir` 或我们自己的 session 元数据取。
4. E8 的"挂死"是外部 kill 的结果；DSH 内部是否有更高层的 turn 超时未验证（本次 60 s 内未自愈）。
5. Q4 的结论基于 headless `--json`；Web 端 Remote 事件流可能更丰富，未测。
