# harness-v1：政务 Agent Harness 工程

> 把实验阶段的"能跑"变成生产可用的**控制面**：身份/授权/审批/审计、工具网关、耐久执行、事实核对、上下文装配、评测棘轮、训练管道、对外 API。
> 本目录是 M0 文档包（T2 产物）。选型依据见 [00-选型调研.md](./00-选型调研.md) 与 [00-选型矩阵.json](./00-选型矩阵.json)（T1 产物，**已验收，不得推翻**）。

## 一句话

实验日志 [experiment-log.md](C:/Users/ASUS/Desktop/workspace/tasks/experiment-log.md)（E01–E133）证明的是"Agent 能跑、工具链能跑、上下文能压、并发能扛"；**还没证明的是"它在真实政务系统里安全、可审计、可恢复、可评测"**。本工程补的就是这一层。

## 16 子系统判定矩阵

| id | 子系统 | 判定 | 优先级 | 里程碑 |
|---|---|---|---|---|
| A | Loop 集成与 hook | 采用 | P0（仅 spike） | M2 |
| B | 工具系统与网关 | 混合 | P0 | M1 |
| C | 上下文装配与记忆 | 混合 | P1 | M5 |
| D | Multi-Agent | 暂缓 | P2 | 评审后 |
| E | 身份 RBAC 与租户 | 混合 | P0 | M2 |
| F | 授权与审批 | 混合 | P0 | M1–M2 |
| G | 审计 | 混合 | P0 | M1 |
| H | 沙箱与出网 | 混合 | P0 | M2 |
| I | 工具供应链 | 混合 | P0 | M2 |
| J | 事实层 | **自研** | P0 | M1–M3 |
| K | 耐久执行 | 混合 | P0 | M1–M3 |
| L | 状态服务 | 采用 | P0 | M1 |
| M | 评测 | 混合 | P1 | M4 |
| N | 可观测与成本 | 混合 | P1 | M6 |
| O | 训练支撑 | 混合 | P1 | M7 |
| P | 交付面 | 混合 | P1 | M6–M7 |

**判定分布**：采用 2（A、L）｜混合 12｜自研 1（J）｜暂缓 1（D）。许可证红线已排除：immudb / restate（BSL-1.1）、inngest（SSPL）、arize-phoenix（ELv2）、autogen（CC-BY-4.0 且归档）；langfuse / litellm 只可用 MIT 核心，打包须排除 `ee/`、`enterprise/`。

## 里程碑

| 阶段 | 主题 | 出口 |
|---|---|---|
| M0 | 文档包（本目录） | 11 份文档 + 五份契约写死 |
| M1 | 控制面最小闭环 | pytest ≥60 绿；五路径 demo；崩溃重放 dup=0 |
| M2 | 权限与隔离落地 | 去掉 `danger-full-access` 仍跑通 A3 22 步链 |
| M3 | 耐久执行硬化 | 三类故障注入一致；补偿与死信可演练 |
| M4 | 评测棘轮 | 三层指标；judge κ≥0.7；≥10 回归；红队 ≥30 |
| M5 | 上下文装配 | assembler + 压缩器五要素 + 探针进门禁 |
| M6 | 交付面 | API 契约 + 模型 fallback + 发布治理 + OTel |
| M7 | 训练支撑与内网 | 飞轮贯通 + 离线包 + 断网演练 |

## 五份写死的契约（M1 实现依据）

1. **六步管线**：`validate → decide → claim → execute → verify → commit`（[04](./04-架构与控制面设计.md) §2）
2. **ToolSpec** 12 字段（[04](./04-架构与控制面设计.md) §3.1）
3. **SQLite 七表**（[04](./04-架构与控制面设计.md) §3.3）
4. **审计六事件 + hash 链**（[04](./04-架构与控制面设计.md) §3.2）
5. **TrajectoryRecord**：M1 必填 16 字段 + O 阶段扩展（[04](./04-架构与控制面设计.md) §3.4、[07](./07-训练支撑与数据飞轮.md) §1）

## 验收命令

M0 的文档一致性由主代理用内联脚本核查（不入库），检查四项：11 份文件齐全非空、16 个 id 覆盖、内部链接存在、★ 与 00 §8 一致。

```bash
# M1（T-01 交付后）
python -m pytest harness-v1/tests -q
python harness-v1/scripts/demo_m1.py

# 回归：既有评测资产未被破坏
cd agent-eval-v1 && python tests/test_selfcheck.py
```

## 文件导航

| 文件 | 内容 |
|---|---|
| [00-选型调研.md](./00-选型调研.md) / [00-选型矩阵.json](./00-选型矩阵.json) | T1 调研与机器可读矩阵（已验收） |
| [01-能力盘点.md](./01-能力盘点.md) | 现有资产盘点与复用/不复用清单 |
| [02-缺口与工程项.md](./02-缺口与工程项.md) | A–P 16 子系统逐项：证据→设计→交付物→验收→依赖 |
| [03-DSH原生能力核对.md](./03-DSH原生能力核对.md) | rc.5 开/配/验/补四分法 + 4 个待验证问题 |
| [04-架构与控制面设计.md](./04-架构与控制面设计.md) | 分层图、数据流、durability boundary、五份契约 |
| [05-评测与指标体系.md](./05-评测与指标体系.md) | 三层评测、轨迹指标、judge 校准、软阈值、棘轮、红队 |
| [06-业界实践对照.md](./06-业界实践对照.md) | 14 项业界补齐 + 来源链接 + 落地映射 |
| [07-训练支撑与数据飞轮.md](./07-训练支撑与数据飞轮.md) | 轨迹 schema、rollout 环境、飞轮接口 |
| [08-对外API与多模型适配.md](./08-对外API与多模型适配.md) | API 契约、错误码、鉴权密级、路由 fallback、发布治理 |
| [09-路线图与验收.md](./09-路线图与验收.md) | M0–M7 出口标准、依赖图、7 项对比实验门禁、风险册 |
| [10-可执行backlog.md](./10-可执行backlog.md) | 23 张任务卡（T-01 起）与派工模板 |

## 执行纪律

- 子代理先调研开源社区与 DSH 插件；**完全匹配才采用**，否则自研；
- 未采用高 stars 开源项目时，**必须多次对比实验并先向用户汇报**（[09](./09-路线图与验收.md) §4）；
- 主代理验收通过后才开下一张卡；每张卡完成后回写 [experiment-log.md](C:/Users/ASUS/Desktop/workspace/tasks/experiment-log.md)（E134 起）；
- GPU 任务必须用真实 GPU（`westd:31621`，隧道 6017），**不得用 mock 冒充性能结论**；
- **不得修改 pacer 代码、不得中断 Pacer 耐久跑**；不得修改 agent-eval-v1 / compliance-v1。

## WP2（E193）新增：一键登录链接（仅本地演示，生产禁用）与网关审批台

- 审批台一键登录：`http://127.0.0.1:<port>/#key=reviewer-key`
  （等价于在"当前身份"下拉框里选 reviewer）。**生产禁用**：URL 会进历史
  记录/代理日志/截图，生产请走 SSO。
- 网关审批台：`GET /v1/approvals/deferred` +
  `POST /v1/approvals/deferred/{id}/decide`。DSH L2 插件对
  `require_approval` 改为"挂起 → 等人工裁决 → 回填 allowed-once"；
  未配置人审通道（`GOV_APPROVAL_HUMAN_URL`/`_TOKEN`）时保持
  `reject(no_human_approver)` 的 fail-closed 行为。
