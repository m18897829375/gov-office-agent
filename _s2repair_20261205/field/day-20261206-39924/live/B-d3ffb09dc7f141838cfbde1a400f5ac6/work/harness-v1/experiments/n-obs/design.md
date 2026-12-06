# 对比实验 N：可观测后端三臂对照（预登记）

> 任务：T25｜日期：2026-11-24｜作者：子代理 t25-cmp-obs
> 状态：**预登记（先写后跑）**。运行前不改本文件的"判据"与"轮次"两节。

## 0. 目标

回答 M7 的监控选型：**一次 Agent 运行里，工具级 trace 用哪套后端**。三臂：

| 臂 | 做法 |
|---|---|
| **A 自研** | 用 DSH `--json` 事件流（`session/status/tool_call/tool_result/text/final`）+ 我们的 `audit` 事件，拼成 `session → turn → step → tool_call` 树；零外部依赖 |
| **B DSH 原生 OTel → Jaeger** | 隔离 home 挂 `@deepseek-ai/dsh-otel` + `@deepseek-ai/dsh-session-telemetry-otel`，`exporter.url` 指向本机 OTLP（先捕获、再 Jaeger）；跑真实 `moe-a3b@6017` |
| **C Langfuse core** | 仅评估 MIT 部分；若离线无法起（需 Postgres + ClickHouse + Redis + 对象存储）则如实记 `unavailable` |

## 1. 预登记假设（跑前写下，跑后对照）

- **H1**：DSH 原生 OTel 适配器导出的是 **OTLP logs**（每个 Session 事件一条 `session-log` 记录），**不是 spans**；因此 Jaeger（traces 后端）**看不到 trace**。
- **H2**：`dsh-session-telemetry-otel` 默认 `FEEDBACK_ONLY`：**没有显式 feedback 就不导出**；headless 下若无法触发 feedback，则导出量为 **0**。
- **H3**：若要"每次工具调用一个 span"，必须由**消费方自写 instrumentation**（`ctx.otel.createEventReporter` 只提供通道，不提供 span）。
- **H4**：OTel 的额外开销应主要来自 HTTP 导出排队，**token 增量为 0**（遥测不进模型上下文）。
- **H5**：Langfuse core 离线部署需要 ≥3 个外部服务，政务内网不可接受。

## 2. 指标（每臂都要有）

| 指标 | 定义 |
|---|---|
| **链路完整率** | 有对应 span 的工具调用数 / 工具调用总数（span = 带 `callId` 且 parent 正确的记录） |
| **开销** | 3 轮墙钟中位数（开/关遥测）；vLLM `prompt+generation` token 增量 |
| **离线可部署** | 外部服务数、是否需 JVM/Docker/外置 DB、二进制能否 vendor |
| **审计关联** | 能否按 `task_id/session_id/callId` join 回 audit 事件 |
| **查询能力** | 按任务/时间/错误检索；保留期 |
| **许可** | 引用 `00-选型调研.md` §8，不新增未取数星数 |

## 3. 轮次与判据（预登记）

- **轮次**：每臂 **3 轮**；若某臂机制层不可用（如 C 拉起失败），记 `unavailable` 并给依赖清单，不补假数据。
- **判据（M7 选型）**：
  - J1 链路完整率 ≥ **95%**
  - J2 墙钟开销 ≤ **10%**
  - J3 离线：外部服务 **≤1 个**（且可 vendor）
  - J4 审计可 join（`callId` 或 `session_id` 能对回 audit）
  - J5 许可 MIT/Apache/BSD
- **选型规则**：满足 J1–J5 的臂优先；若都满足，选外部服务最少者。

## 4. 实验环境

- 本机 Windows + DSH **0.2.2-rc.5**（隔离 `DSH_HOME=experiments/n-obs/dsh-home`）
- 引擎：`http://127.0.0.1:6017/v1`（`moe-a3b`，真实 GPU）
- 任务：**3 次 pwsh 调用**（短，单轮；用来产生可数的工具调用）
- **Pacer 耐久跑在跑**：跑前读 `pacer/evidence/durability/durability.state.json` 确认 `engine_ok=true`；单并发；跑前跑后读 6017 `num_requests_waiting`

## 5. 明确不做

- 不改 `~/.dsh`、`runs/h0-20261117/dsh-home`、任何既有 profile
- 不启常驻服务（Jaeger 跑完 kill；捕获服务器超时自退）
- 不装系统包；不写 `00`–`10`、`experiment-log.md`、`src/`、`plugins/`、`eval/`、`context/`、`api/`
