# ADR 0001：DSH 是唯一产品运行时

- 编号：0001
- 决策日期：2026-12-01
- 决策人：业务方（用户）+ lead；执行：子代理（DeepSeek-Flash）
- 相关：[业务契约](../office-business-contract.md)、[AGENTS.md](../../AGENTS.md)

---

## Status

**Accepted（B1/B2A/B2B/B3 已落地；B4 生产化与 B5 试点待外部条件）。**

本 ADR 确定“方向与边界”。截至 2026-12-01：B1 —— 产品默认引擎已切 `dsh`、部署包已含 `dsh/` 与 `mcp/` 接线（DSH 本体走独立离线 payload）；B2A —— profile 已开 `agent-instructions`/`skill`/`skill-filesystem`/`tool-skill`/`tool-ask-user`，S1/S2/S3 三个场景 skill 落地，`biz_read_context` 返回 `contract` + `allowed_tools`，契约四处同源齐备；B2B —— 去掉 prompt 里的写死步骤脚本、状态前置，e2e 五轮（`03/04/06/07/08`）稳定 6/6；B3 —— 工作台任务详情接上 AI 会话面板、`POST /messages` 继续修改、`POST /materials` 文本材料，浏览器等价 HTTP 走查 26/26、join 100%。**尚未落地**：B4（生产化）与 B5（试点）依赖外部条件；产物元数据里 `session_id` 的 DB 落库仍占位。Context 的偏差表保留 B1 前的历史现状，仅用于解释当初为什么改。

---

## Context

### 1. 当初为什么 DSH 是可选的

产品链路先立起来的是“业务壳”：状态机（`review/`）、网关（六阶段 `validate/decide/claim/execute/verify/commit` + journal）、审计双链、人审回退、API/UI。生成侧另有两个引擎：

- `fixture`：合成样例，用于 CI/断网；
- `real`：直连 `127.0.0.1:6017/v1/chat/completions` 一次调用 + 确定性校验（日志 **E181** 记录了这个起点：“改造前业务**根本不经过 DSH**”）。

DSH 是后来接进来的（E181），接法是在 e2e 入口加一条分支：`run_e2e.py --engine dsh`。

### 2. 偏差证据（B1 前的历史现状，可复核；标 **✔ B1** 者已关闭）

| # | 偏差 | 证据 |
|---|---|---|
| D1 | **DSH 是可选 e2e 引擎**，不是产品路径（**✔ B1 已关闭**：`--engine` 默认已改为 `dsh`） | [`run_e2e.py`](../../harness-v1/scenarios/e2e/run_e2e.py) 的 `--engine` 取值为 `real`/`mock`/`dsh`，B1 前**默认 `real`**；要跑 DSH 必须显式 `--engine dsh` |
| D2 | **产品默认用 fixture/real** | [`验收/DSH-GPU-ACCEPTANCE.md`](../../验收/DSH-GPU-ACCEPTANCE.md) 开篇：“DSH 不是本产品的运行时依赖：产品默认用 fixture/real 生成器……DSH 目前是可选的验收运行时” |
| D3 | **部署包不含 DSH 本体**（**✔ B1 已关闭**：`dsh/`、`mcp/` 已入包，本体走独立离线 payload） | [`deploy/README.md`](../../harness-v1/deploy/README.md) §5 现为“DSH 是运行期依赖（本体走独立离线 payload）”；B1 前为“本包**不含** DSH 本体”，仅含 Python 侧 + wheel + 夹具 |
| D4 | **执行报告同口径** | [`上线前五项关键工作-执行报告.md`](../../上线前五项关键工作-执行报告.md) §13 开头：“这里的 DSH 是 **e2e 验收运行时**，不是产品运行时依赖……若要把 DSH 变成产品运行时，需补打包、Linux 路径、安装、systemd、模型侧交付等” |
| D5 | **业务 profile 关掉 DSH 原生工具**（**部分 ✔ B2A**：已开 `agent-instructions`/`skill`/`skill-filesystem`/`tool-skill`/`tool-ask-user`；fs/bash/subagent 仍关） | [`dsh/profile/cordis.patch.yml`](../../harness-v1/dsh/profile/cordis.patch.yml) 把 `tool-fs`/`tool-fs-search`/`tool-bash`/`tool-pwsh`/`tool-jobs`/`tool-working-directory`/`tool-web`/`web*` 全部 `disabled: true`，业务工具只有 6 个 MCP 工具。B1 前 DSH 在这里只当“模型循环 + 工具调用 + 会话日志”，原生 Agent 能力（读写文件、跑命令、子代理、技能）全关 |
| D6 | **质量与稳定性证据是“单点通过”** | `gpu-accept-01/02` 连续两次 fail（S2 修订轮先 `draft_write` 再 `revision_revise`），修 prompt 后 `gpu-accept-03` 5/5（E206 / 验收文档 §2）→ 说明“跑通”依赖模型按契约选工具，不是结构性保证 |

### 3. 为什么必须改

- **卖点就是“可追溯”。** 如果执行不经过 Agent 运行时，就没有“模型这一轮读了什么、调了什么工具、拿了什么结果、为什么这么写”的会话级证据链；只剩一个 HTTP 请求 + 一份输出，事故时无法复盘。
- **两套路径必然漂移。** `real` 直连和 DSH 路径是两套行为；e2e 绿了不代表产品路径绿（D6 就是反例）。
- **契约要能约束模型，就必须在模型真正待的地方写。** B1 前契约只写在文档和 prompt 里；DSH 会话的 persona / 上下文工具才是模型每次必读的位置（B2A 已把契约落进 persona、`agent-instructions` 与 `biz_read_context.contract`）。
- **“工具链跑通 ≠ 业务可用”已被写进红线**（AGENTS.md §5）。继续用可选 e2e 引擎演示闭环，等于把演示当交付。

---

## Decision

1. **DSH 是唯一产品运行时。** 所有产品任务（S1–S5、含支撑场景）必须经过 DSH 会话执行；会话 ID 是产出的必带元数据。
2. **`fixture` 只用于测试**（单测/CI/断网演示），**`real` 退出产品路径**。`real` 直连可以保留为“引擎健康检查/对照实验”，但不得作为任何用户可见任务的执行路径。
3. **业务壳保留且是权威**：状态机、人审（approve/reject/revise/restore/finalize）、审计链、网关六阶段、幂等与 journal 都不搬进 DSH。DSH 负责“理解 + 起草 + 调工具”，业务壳负责“对不对、能不能定稿”。
4. **业务契约四处同源**：`AGENTS.md`（根）、office preset persona（DSH agent preset）、`biz_read_context` 铁律块、[`docs/office-business-contract.md`](../office-business-contract.md)。四处措辞可以不同，**结论必须一致**；改一处必须同步另外三处。
5. **不用 `danger-full-access`。** 产品链路权限模式固定为受控写（workspace-write 级）+ 工具白名单；工具审批（DSH 层）与业务人审（业务层）分离，互不替代。
6. **DSH 版本冻结在 `0.2.2-rc.5`。** 升级必须过评测门禁 + 回滚演练；升级不属于日常变更。
7. **集成 DoD**：100% 产品任务走 DSH；0 直连模型；100% 产物带 `session_id`；`mock=false`。

---

## Consequences

### 正面

- 每个产出可回溯到“哪次会话、哪几步工具调用、哪个 revision、谁批准的”，审计链闭合。
- 契约有唯一落点，模型每次会话都被约束，减少“这次听话下次不听话”。
- 只有一条执行路径，验收口径不再分叉（不用再解释“e2e 绿但产品红”）。

### 负面 / 代价

- **性能与成本**：DSH 路径约为直连的**一个数量级**（E181：三场景 e2e 86.89 s / 7 会话 / 28 次工具调用，直连 `c5-real-003` 为 8.81 s / 5 次请求）。对“单份 ≤3 分钟”的 S2 验收目标，需要实测确认仍在预算内（**待复核**：缺 DSH 路径下的 S2 单份耗时分布）。
- **稳定性**：模型工具选择错误会直接导致失败（D6）。缓解手段是把约束做成**工具面限制**（修订轮不暴露 `biz_draft_write`），而不是只写 prompt（验收文档 §7 第 2 条已登记）。
- **部署复杂度**：部署包要补 DSH 本体、Linux 路径、Node 运行时、systemd 单元、离线安装与回滚。B1 已把 `dsh/`+`mcp/` 入包并加 `install_dsh.*` 校验 rc.5；**Linux 侧离线演练仍未重做**（`deploy/README.md` §6）。
- **原生能力被关**：为了让模型只能走业务工具，profile 关了 fs/bash/skill/subagent。代价是 DSH 的通用 Agent 能力在业务路径上不可用——这是**有意的收敛**，不是缺陷。
- **迁移工作**：主路径切换、GUI/API 默认引擎切换、产物元数据补 `session_id`、老 run 目录的兼容说明、评测脚本改口径。

### 需要同步更新的落点

| 落点 | 现状 | 目标 |
|---|---|---|
| `run_e2e.py` 默认引擎 | B1 前默认 `real` | **已完成（B1）**：默认 `dsh`，`real` 降级为对照 |
| 部署包 | B1 前不含 DSH，也不含 `mcp/` | **已完成（B1；DSH 本体独立 payload）**：`dsh/`、`mcp/`、`review/`、`scenarios/`、`web/` 已入 tree，`mcp==1.27.0` 入 wheel，`install_dsh.*` 校验 rc.5 |
| 产物元数据 | B1 前部分带 DSH 会话 | **B3 已绑响应/端点**（`task_session_binding` + 任务详情会话面板 + `/sessions` 证据）；**DB 侧 `session_id` 仍占位**（未落库），留 B4 |
| 步骤脚本 / 状态前置（B2B） | B2A 前 prompt 里写死工具步骤与顺序 | **已完成（B2B）**：去掉步骤脚本、状态前置；e2e `03/04/06/07/08` 五轮均 6/6（`01/02` MALFORMED_RESPONSE、`05` 旧计量口径，作历史失败保留） |
| 契约同源四处 | B1 前 2 处（AGENTS.md、docs/office-business-contract.md） | **已完成（B2A）**：4 处已齐全 —— ① `AGENTS.md`（`agent-instructions` 注入，证据 `context-evidence.json`）；② `dsh/profile/cordis.patch.yml` persona；③ `biz_read_context` 的 `contract` + `allowed_tools`；④ `docs/office-business-contract.md` |

> “现状”列是 B1 前的历史；“目标”列标注 B1/B2A 已完成/部分完成，其余留 B2B/B3。本 ADR 本身只做决策记录，不含实施代码。

---

## Alternatives

| 方案 | 为什么没选 |
|---|---|
| **A. 维持现状（DSH 可选）** | 演示能过、交付不成立：可追溯性缺失，两套路径必然漂移；且与“卖过程”的定位直接冲突 |
| **B. 只用 `real` 直连 + 自研编排** | 等价于自己重写 Agent 循环（工具调用、上下文压缩、审批、会话日志），成本高且证据链自证；DSH 已经提供，重造违反“DSH 已有的只做开/配/验” |
| **C. 换其他 Agent 框架** | 需要重新做沙箱、审批、审计、会话持久化、headless 事件流；已有 rc.5 的证据与 profile 全部作废，迁移风险大于收益 |
| **D. 把 DSH 当黑盒，只信它的输出** | 无法回答“模型读了哪些材料、调了哪些工具”，审计要求不满足；且业务状态机会失去唯一权威 |
| **E. 双运行时长期并存（DSH 主 + real 备）** | 只在故障切换期可接受；长期并存意味着两套行为、两套验收，回到 A 的问题 |

---

## 逐版查询与恢复

任务详情的 `revisions` 和单版查询都提供来源字段。AI 首稿和修订的 `dsh_session_id` 是实际执行写入的 DSH 会话号。同一会话可以写多个版本，即使两个版本的正文哈希相同，也分别核对任务号、版本号和产物 SHA-256。手改版沿父版、回退版沿回退目标查找 `origin_revision` 与 `origin_dsh_session_id`。定稿记录被批准版本及其来源，人审和定稿动作的执行人保存在审批记录和审计链中。

旧库升级保留未知来源。读取缺少来源的任务或版本时，服务核对同一运行目录的会话元数据、原生会话号、成功且非重放的业务写回执以及数据库产物摘要。标准输出截断时可以按同一原生会话、工具名和调用号读取完整 `session.v4.jsonl` 结果。证据缺失或相互矛盾时保留空值。会话退出状态、接口响应和实际写入分别统计。[逐版恢复实证](../../验收/results/notice-20261204-trace01/16-revision-proof.json) · [部分写入后的失败复核](../../验收/results/notice-20261204-trace01/21-partial-write-recovery.json)

## Evidence

| 证据 | 路径 | 说明 |
|---|---|---|
| DSH 真跑闭环（历史 E206 5 断言；B1 6/6，7 会话 / `mock=false`） | [`验收/DSH-GPU-ACCEPTANCE.md`](../../验收/DSH-GPU-ACCEPTANCE.md) | 三轮 run：2 fail（同处复现）+ 1 pass；失败根因链与修复点 |
| 3 轮 run 目录 | `harness-v1/runs/e2e/gpu-accept-20261201/gpu-accept-0{1,2,3}/` | `summary.json`、`mcp-links.ndjson`、`dsh/<label>/events.jsonl`、`runtime/review.db` |
| 部署包（B1 前不含 DSH → **B1 已入包**） | [`harness-v1/deploy/README.md`](../../harness-v1/deploy/README.md) §5、§9 `wp13-b2b2` | B1 前“本包不含 DSH 本体”；B1 后 `dsh/`+`mcp/` 入 tree、DSH 本体走独立 payload（约 1.08 GB，`install_dsh.*` 校验 `0.2.2-rc.5`）；checksums 468/467/467 |
| 装后自检（B1 deploy） | [`deploy/evidence/b2b2-windows/verify-report.json`](../../harness-v1/deploy/evidence/b2b2-windows/verify-report.json) | Windows `-SkipPytest` 装后自检 **11/11 PASS**，`dsh_runtime=0.2.2-rc.5`、`mcp=1.27.0` |
| 默认引擎 = real（**历史（B1 前）**；B1 已改默认 `dsh`） | [`harness-v1/scenarios/e2e/run_e2e.py`](../../harness-v1/scenarios/e2e/run_e2e.py) `--engine`（B1 前 `default="real"`，现 `default="dsh"`） | 证明当年 DSH 是可选分支；B1 后已成默认路径 |
| profile 关原生工具 | [`harness-v1/dsh/profile/cordis.patch.yml`](../../harness-v1/dsh/profile/cordis.patch.yml) | 6 个业务 MCP 工具以外全 disabled |
| 接入实验（成本、join、越权拒绝） | 日志 **E181** | 86.89 s / 7 会话 / 28 次工具调用；`exact` 28/28；`biz_finalize` 不存在（越权拒绝） |
| GPU 现场缺陷与修复 | 日志 **E206**、执行报告 §13 | `_REVISE_STEPS` 硬约束；28 passed；全量 914 passed |
| 全量回归 | 日志 **E205**、**E206**；B1 `_wp13_baseline/b1-pytest-957.log`、`b1-deploy-pytest-965.log`；B2A `_wp13_b2a/b2a-pytest-lead.log`；B2B `_wp13_b2b/b2b-pytest-lead2.log`；B3 `_wp13_b3/b3-pytest-lead.log` | 历史 E206：**914**；接入前基线 **925**；B1 前段 **942**；B1 路径批 **957**；B1 deploy **965**（115.35 s）；B2A **983**（101.47 s）；B2B **992**（117.73 s，exit 0）；B3 **1020**（140.98 s，exit 0）；B1/B2A/B2B e2e 均 6/6 |
| B3 工作台（HTTP 同序走查） | [`_wp13_b3/http-accept.json`](../../harness-v1/_wp13_b3/http-accept.json)、[`http-accept.log`](../../harness-v1/_wp13_b3/http-accept.log)、截图 [`b3-task-page-panel.png`](../../harness-v1/_wp13_b3/b3-task-page-panel.png) | **26/26** 步全过、join **100%**：3 个 DSH 会话覆盖 r1–r4、`final=r4`；review 链 9 事件、control 链 14 事件、`tool.executed` 7 条；`engine=dsh`、`mock=false`；任务详情 AI 会话面板 + `POST /messages`（草稿态继续改、`pending_review`/`approved` 409）+ `POST /materials`（S2-only、≤3 篇、≤8K、类型白名单），**未新增工具执行入口** |
| B2B 五轮 e2e 与 dedup 计量 | [`_wp13_b2b/e2e-summary.json`](../../harness-v1/_wp13_b2b/e2e-summary.json)、[`b2b-e2e-07/summary.json`](../../harness-v1/runs/e2e/b2b-20261201/b2b-e2e-07/summary.json) | `03/04/06/07/08` 五轮 6/6；`01/02`（MALFORMED_RESPONSE，prompt 已修）、`05`（旧计量口径）保留为历史失败；`07` 同 args 幂等重放 = 1 行 `tool_calls` + 1 条业务轨迹 + 1 条 dedup，断言 3 的 1:1 只算非 dedup 轨迹（`dedup_trajectory` 单列），业务断言 1/2/5/6 未动 |
| B2A 上下文 / 技能 / `contract` | [`b2a-smoke-04/context-evidence.json`](../../harness-v1/runs/e2e/b2a-20261201/b2a-smoke-04/context-evidence.json)、[`b2a-e2e-01/summary.json`](../../harness-v1/runs/e2e/b2a-20261201/b2a-e2e-01/summary.json) | AGENTS.md 注入（`agent_instructions_sources=["AGENTS.md"]`）、office persona、技能目录 S1/S2/S3、`skill(name=s2-doc-draft)` 实际调用、请求面 11 个工具；`b2a-e2e-01` 6/6、158.27 s、7 会话、32 次工具调用 |
| DSH 原生能力口径与版本策略 | [`harness-v1/03-DSH原生能力核对.md`](../../harness-v1/03-DSH原生能力核对.md) | “DSH 已有的只做开/配/验”；M2–M3 冻结 rc.5 |

---

## Links

- 业务契约：[docs/office-business-contract.md](../office-business-contract.md)
- 所有会话必读：[AGENTS.md](../../AGENTS.md)
- 场景与状态机：[harness-v1/scenarios/README.md](../../harness-v1/scenarios/README.md)
- DSH 原生能力核对：[harness-v1/03-DSH原生能力核对.md](../../harness-v1/03-DSH原生能力核对.md)
- 部署：[harness-v1/deploy/README.md](../../harness-v1/deploy/README.md)
- 验收：[验收/DSH-GPU-ACCEPTANCE.md](../../验收/DSH-GPU-ACCEPTANCE.md)
- 执行报告：[上线前五项关键工作-执行报告.md](../../上线前五项关键工作-执行报告.md)
- 实验日志：[experiment-log.md](C:/Users/ASUS/Desktop/workspace/tasks/experiment-log.md)（E131 / E181 / E184 / E204 / E205 / E206）
