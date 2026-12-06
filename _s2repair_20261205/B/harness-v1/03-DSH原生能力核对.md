# 03-DSH 原生能力核对（安装版 0.2.2-rc.5）

> 原则：**DSH 已有的，只做"开 / 配 / 验"，不重复造。** 本文是 M1–M2 的配置依据，也是 M2 spike 的验证清单。
> 证据来源：安装版 `@deepseek-ai/dsh` **0.2.2-rc.5** 的 [packages.md](C:/Users/ASUS/AppData/Local/Programs/DeepSeek Harness/resources/app.asar/dsh/node_modules/@deepseek-ai/dsh-agent-preset/skills/dsh-doc/references/packages.md)（542 行，插件全集）+ T1 的 [00-选型调研.md](./00-选型调研.md) §3。
> **注意版本差**：实验 pin 的是 `0.2.2-rc.3`，机器装的是 `0.2.2-rc.5`；本文一律以 rc.5 为准，版本决策见 [09-路线图与验收.md](./09-路线图与验收.md) 风险登记。

---

## 0. 四分法定义

| 动作 | 含义 | 判定标准 |
|---|---|---|
| **开** | 该能力默认关闭或实验里被关掉，只需在 profile 打开 | 打开后有单测或冒烟证据，且不破坏既有链路 |
| **配** | 能力已存在，需要写配置或策略文件 | 配置项有文档依据 + 一份可回滚的配置样例 |
| **验** | 能力声称存在但行为未实测（RC 版本） | 有可复现实验脚本 + 结论（PASS/FAIL/降级） |
| **补** | DSH 没有、开源也没有完全匹配件 | 自研薄层，且在 [02](./02-缺口与工程项.md) 有对应验收命令 |

---

## 1. 16 子系统 × DSH 原生（开 / 配 / 验 / 补）

| 子系统 | DSH 已提供（rc.5 包名） | 动作 | 本工程要补的（自研薄层） |
|---|---|---|---|
| A Loop | `dsh-agent-loop`、`dsh-hooks-codex`/`dsh-hooks-claude-code`、`dsh-tool-call-timeout-policy`、`dsh-plan-mode`、`dsh-tool-ask-user` | **验** | 无（只做 spike） |
| B 工具 | `dsh-mcp-client`、`dsh-mcp-manager`、`dsh-mcp-resources`、`dsh-tools`、`dsh-tool-executor-native`、`dsh-skill`/`dsh-skill-filesystem`、`dsh-plugin-manager`、`dsh-acp` | 开 + 配 | 元数据/限流/错误分类/审计挂钩/结果预算 |
| C 上下文 | `dsh-compaction-basic`、`dsh-compaction-tool-result-pruner`、`dsh-compaction-image-offload`、`dsh-spill-policy`、`dsh-session-projection`、`dsh-session-reference`、`dsh-attachment-local` | 开 + 配 | assembler/预算账目/记忆治理/保真评分 |
| D 多 Agent | `dsh-subagent*`、`dsh-agent-team`、`dsh-tool-agent-team`、`dsh-tool-workflow`、`dsh-workflow-ptc`、`dsh-acp` | **暂不启用** | 无（先出门禁设计） |
| E 身份 | `dsh-api-remote-access`、`dsh-workspace`、`dsh-authorization`、`dsh-credentials-local` | 开 + 配 | Keycloak 对接、租户模型、身份注入 |
| F 审批 | `dsh-user-approval`（fail-closed waterfall）、`dsh-permission-presets`、`dsh-experimental-auto-review`、`dsh-plan-mode` | **验** + 配 | 审批单状态机、参数绑定、超时阻塞、队列 API |
| G 审计 | `dsh-session`、`dsh-session-persistence-jsonl`、`dsh-storage-domain` | 开 | hash 链、保留期/导出、trace 关联 |
| H 沙箱 | `dsh-sandbox-local`（bwrap / landlock-run / Seatbelt / Windows ACL restricted token，fail-closed）、`dsh-sandbox-policy`、`dsh-fs-sandbox`/`dsh-pwsh-sandbox`/`dsh-bash-sandbox` | 开 + 配 | egress、凭据隔离、撤销开关、逃逸用例 |
| I 供应链 | `dsh-mcp-manager`、`dsh-mcp-resources`、`dsh-plugin-manager`、`dsh-plugin-package-inventory-deepseek` | 开 + 配 | allowlist、清单哈希固定、描述不可信 |
| J 事实层 | `dsh-fs-observation-policy`、`dsh-workspace-changes` | 参考 | **全部自研**（receipt/verify/重复副作用） |
| K 耐久 | `dsh-session-checkpoint-policy`（模型请求与工具副作用前的语义检查点） | 开 | journal/补偿/死信/故障注入 |
| L 状态 | `dsh-storage-sqlite`、`dsh-session-query-sqlite`（FTS5）、`dsh-session-projection-cache` | 开 | 业务 schema 与迁移 |
| M 评测 | `dsh-session-stats`、`dsh-session-turn-outline`、`dsh-tool-session-query` | 开 | 三层口径/轨迹指标/校准/棘轮/红队 |
| N 观测 | `dsh-otel`、`dsh-session-telemetry-otel`、`dsh-host-product-telemetry-otel`、`dsh-token-meter` | 开 + 配 | agent 指标、预算熔断、自治分级、采样 |
| O 训练 | `dsh-llm-replay`（从会话 JSONL 重建模型块，无 GPU 回放）、`dsh-message-feedback`、`dsh-command-feedback` | 开 + 验 | 轨迹 schema、rollout 封装、飞轮接口 |
| P 交付 | `dsh-api-gateway`、`dsh-api-session-controller`、`dsh-api-remote-access`、`dsh-llm-pi-ai`、`dsh-llm-retry`、`dsh-webhook`、`dsh-schedule`、`dsh-acp` | 开 + 配 | API 契约、密级路由、发布治理、离线部署 |

**三条直接可执行的配置结论**

1. `dsh-sandbox-local` 在 Windows 上走 **ACL restricted token**、Linux 上走 bwrap/landlock——这意味着**开发机（Windows）与生产（Linux）的沙箱后端不同，必须两套冒烟**（H 子系统）。
2. `dsh-tool-call-timeout-policy` 已经提供 per-tool deadline，网关的 `timeout_ms` **不要另起一套计时器**，直接映射过去，避免两处超时互相打架。
3. `dsh-session-checkpoint-policy` 只在"模型请求前 / 工具副作用前"打点，**不等于业务提交点**；K 子系统的 journal 必须在网关层补，两层语义见 [04](./04-架构与控制面设计.md) §4。

---

## 2. 四个必须验证的问题（M2 前置，按顺序做）

> 这四个问题决定 M2 的架构走向：**能用 DSH 配置解决的，就不写代码**。全部要求"可复现脚本 + 结论"。

### 问题①：headless 下 `ctx.approval` 的 answerer 如何组合？能否按工具粒度判定？

- **为什么重要**：F 子系统的整个实现路径取决于它。如果 answerer 能按工具注册，则审批逻辑写成一个 DSH 插件即可；如果不能，只能在网关侧做门。
- **当前证据**：只有包描述（"one-shot permission decisions dispatched to composed answerers over the approval/request waterfall, fail-closed by default"），**headless 下如何装配未验证**。
- **验证方法**：
  1. 用隔离 home 起 headless：`$env:DSH_HOME='runs/h0-20261117/dsh-home'; dsh --profile dsh-moe-lab --json --approval-policy ask`；
  2. 任务只调一个**写类** MCP 工具，观察事件流里是否出现 `approval` 请求事件、是否阻塞；
  3. 再写一个最小 answerer 插件（只回 allow/deny），看是否被 waterfall 调用、调用参数含什么。
- **判据**：能收到请求 + 能拿到 `tool name / args / session` 三样，即 PASS；只能拿到会话级信息则降级为"网关侧门 + 会话级审批"。
- **影响**：PASS → `approvals` 表与网关解耦，审批走 DSH；FAIL → 审批状态机在网关内实现（工作量上浮约 1 人日）。

### 问题②：审批请求能否携带工具参数与调用者身份？

- **为什么重要**：审批单必须与参数摘要**绑定**（改参数即重新审批），否则"批准 A 实际执行 B"是典型越权路径。
- **验证方法**：问题①的最小插件里打印收到的请求结构；对照 `dsh-user-approval` 的实现（`node_modules/@deepseek-ai/dsh-user-approval` 的 README 与 `lib/`）确认字段。
- **判据**：能拿到 args 或 args 摘要 → PASS，审批单直接存 `args_digest`；拿不到 → 网关必须在调用前生成摘要并通过自定义事件旁路记录。
- **影响**：决定 F 的 `approvals.args_digest` 是"DSH 提供"还是"网关补写"。

### 问题③：MCP stdio server 能否拿到租户/调用者身份？

- **为什么重要**：工具侧若判不了租户，E 的隔离就只能停在会话层，"同机不同租户共用工具进程"会成为横向越权面。
- **当前证据**：`headless-cordis.patch.yml` 里 MCP server 的 env 是启动时固定的（`LAB_SCENARIO` 等），**没有按会话传参的通道**。
- **验证方法**：
  1. 在 profile patch 里试 `!!js process.env.DSH_TENANT_ID` 传值，看 MCP 进程能否读到；
  2. 试 MCP 的 headers/auth（stdio 无 headers，只有 env 与命令行参数）→ 结论大概率是"stdio 只能走 env"；
  3. 备选：网关代理 MCP（Entry/Pacer 模式），由网关在转发时注入身份。
- **判据**：env 可用 → 每会话一进程即可隔离；env 不可用 → **MCP 全部经网关**，身份由网关注入（这会改变 B 的部署形态，必须早定）。
- **影响**：最高。B 子系统架构分叉点。

### 问题④：`--json` 事件流是否足以支撑审计与 trace？

- **为什么重要**：G/N 若能从事件流采齐，就不必再造埋点；否则网关与工具都要补事件。
- **验证方法**：取一份既有 `runs/h0-20261117/*-events.jsonl`，统计每条事件是否含：`tool name`、`args`、`result`、`timing`、`model id`、`token usage`、`error`；对照 G 的六种审计事件与 N 的指标清单做覆盖矩阵。
- **判据**：覆盖 ≥ 80% 的必填字段即 PASS；缺的字段由网关补写并合并到同一条 `trace_id`。
- **影响**：决定 N 的采集点数量与 G 的补写量。

---

## 3. 版本与升级策略（M6 前必须定）

| 项 | 现状 | 要求 |
|---|---|---|
| 实验 pin | `0.2.2-rc.3`（多份脚本硬编码） | 与安装版 rc.5 的差异要有对照表 |
| 安装版 | `0.2.2-rc.5` | 生产候选版本；**升级前必须过评测门禁**（M4 之后才具备条件） |
| 升级回归 | 无 | 固定三件套：A3 22 步链回放、审批/沙箱冒烟、评测冒烟（agent-eval-v1 110 题） |
| 回滚 | 无 | 保留上一版本安装包 + profile 快照；离线环境必须能回滚 |

> 结论：**M2–M3 期间冻结在 rc.5，不追新**；升级动作排到 M6 发布治理里，且必须有回滚演练。

---

## 4. 与 M1 的关系

M1 只做**纯本地库**（policy/audit/state/gateway/fact/metrics/trajectory），不依赖本文的任何 DSH 行为——这意味着四问全 FAIL 也不会阻塞 M1。四问的结论影响的是 **M2 的落地形态**，不影响 M1 的接口设计（M1 的 `Decision` 已预留 `require_approval` 分支）。
