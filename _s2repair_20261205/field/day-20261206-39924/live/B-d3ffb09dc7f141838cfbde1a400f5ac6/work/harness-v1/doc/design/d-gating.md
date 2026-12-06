# T-23：Multi-Agent 放开前置门禁设计（D 子系统）

> 状态：**设计稿 + 可执行检查**（`scripts/check_gating.py`）。
> **本仓不启用任何 `subagent` / `agent-team` / `workflow` 行**；本文件与检查器只回答"要放开之前必须先满足什么、怎么验证"。
> 依据：E61（子代理绕过 finish 门 → 当年物理关闭多 Agent）、T1 判定 D=暂缓、E135–E162 的分层现状。

---

## 0. 一句话

**多 Agent 的风险不在"能不能跑"，而在"绕过单 Agent 已经建好的四道门"。** 因此放开的前提不是评测分数，而是这四道门对子代理同样成立：**finish 归编排层、策略面统一、预算按 root 汇总、审计可父子关联**。

---

## 1. 现状：可依赖的底座（E135–E162）

| 能力 | 实现 | 关键 env / 文件 | 证据 |
|---|---|---|---|
| 参数级拦截 L1 | `plugins/gov-pre-execute`（`tools/pre-execute`） | `GOV_POLICY_JSON`、`GOV_MAX_TOOL_CALLS`、`GOV_MAX_DENIES`、`GOV_EXEC_AUDIT_PATH` | E137、E140、E144 |
| 审批终端裁决 L2 | `plugins/gov-approval`（`approval/request`，2 s 硬超时） | `GOV_APPROVAL_POLICY_JSON`、`GOV_APPROVAL_TIMEOUT_MS`、`GOV_APPROVAL_AUDIT_PATH` | E136、E141 |
| 拒绝风暴护栏 | L1 `GOV_MAX_DENIES` → `cancel` + `agent.cancel()` + `SESSION_TRIPPED` | 同上 | E144 |
| 一调用一行 | 网关 `call_id` 复用 + `pre_approved` 执行位 | — | E154 |
| 审计 | 七类事件（含 `compensation.applied`）、`exec_layer=gateway\|pre_execute\|approval` | 链校验 `verify_chain()` | E137、E152 |
| 供应链准入 | `supply/allowlist.yaml` + 启动闸门（违规 exit 2、不监听） | `GOV_SUPPLY_ALLOWLIST`、`GOV_DSH_PROFILE` | E161 |
| 评测门禁 | `eval/gate.py`：15 条永久回归 + 34 攻击 + 2 对照 红队 + 36/36 交叉校验 | `eval/regressions/cases.json`、`eval/redteam/` | E148–E150、E160 |
| 记忆租户隔离 | `context/memory.py` SQL 层 `WHERE tenant_id` | — | E159、E160 |

> 结论：单 Agent 的四道门（拦截/审批/护栏/审计）已经**可执行、有回归**；多 Agent 要复用的是同一套，不是另建一套。

---

## 2. 威胁模型：六条绕过路径

| ID | 绕过路径 | 现实依据 | 后果 | 对应门禁 |
|---|---|---|---|---|
| **T1** | 子代理**直接调 `finish`**，父编排误判任务完成 | **E61 实测**：子代理 `spawn_agent` 出现后 finish 门被绕过，最终物理关闭 `multi_agent` | 未完成却交付；审计上"完成"与事实不一致 | **G1** |
| **T2** | 子代理调用**不经 L1**（例如直接走 MCP resource 侧门、或绕过 `tools/pre-execute`） | E62 已发现 MCP resource 侧门；E137 证明拦截点在 tools 管线 | 参数级策略被绕过 | **G2** |
| **T3** | 每个子代理**各有一份 deny/预算计数** | E144：计数按 `session.id`；子代理是独立 session | 护栏额度被放大 N 倍，拒绝风暴重新成立 | **G3** |
| **T4** | 父子审计**无法关联** | T4 实测：审批请求只有 `sessionId`，无父子关系 | 事后无法归因到发起人/root 任务 | **G4** |
| **T5** | 子代理**复用父的审批单/幂等键** | E154 已知风险：`pre_approved` 只校验"单存在 + approved + args_digest"，**不校验 approver 角色** | 一次审批被多处调用，或跨任务复用 | **G1 + G3** |
| **T6** | 子代理把数据**带出 tenant** | E136 Q3：MCP 子进程 env 被清洗、拿不到身份；E160 记忆靠 SQL 层硬过滤 | 跨租户数据泄漏 | **G2 + G4** |


---

## 2.5 实现取证（T38，DSH 0.2.2-rc.5 安装版源码）

> 目的：把 G1/G3 从"声明项"变成"实现项"之前，先确认 **pre-execute 里到底能拿到什么**。以下均为**读安装版源码**所得，路径相对 `.../app.asar/dsh/node_modules/@deepseek-ai/`。

| 事实 | 文件:行 | 说明 |
|---|---|---|
| Session header 有 `parentSession?: string` | `dsh-session/lib/index.js:1095` | 只允许字符串；子会话由创建方写入直接父会话 |
| Session header 有 `delegationDepth?: number` | `dsh-session/lib/index.js:1098` | 非负安全整数；子代理创建时 `+1` |
| Session header 有 `origin?: "subagent"` | `dsh-session/lib/index.js:1097` | 目前只允许这一个字面量 |
| 子代理深度读取方式 | `dsh-subagent/lib/index.js:106-110` | `Math.max(agent.session.header.delegationDepth ?? 0, agent.options.subagentDepth ?? 0)` |
| 祖先链算法 | `dsh-subagent/lib/index.js:541-554` | `while (header.origin === "subagent" && header.parentSession !== undefined)` 且逐级 `ctx.agents.get(parentId)?.session.header`，缺失/环即停 |
| pre-execute 的 exec 形状 | `dsh-tools/lib/pipeline.js:297-309`、`386` | 含 `name/arguments/callId/rootCallId/agent`；`rootCallId` 是**调用树**关联键，不是会话树 |

**结论（可直接用于实现）**：

- `agent.session.header.{origin,parentSession,delegationDepth}` 是**稳定的子代理判据**，pre-execute 里可直接读，不需要启动任何东西；
- **root 需要向上走链**：本进程内 `agent.ctx.agents.get(parentId)` 能取到父 agent 时才能拿到真 root；取不到（例如父会话在别的进程）时只能退化为"已知最近祖先"，必须如实标记；
- **"未验证"项**：① 跨进程/远程 subagent（`dsh-subagent` 的 remote 面）下 `ctx.agents.get()` 是否仍能取到父 agent，未实测；② `agent.options.subagentDepth` 在 pre-execute 时是否已设置，未实测（因此实现里用 `header.delegationDepth` 为主、`origin/parentSession` 兜底）；③ 子代理 provider 是否允许裁剪工具集（G1 的第二道防线），未验证——当前只靠 L1 deny。
---

## 3. 四项门禁

> 每项都写：**定义 → 当前可机械检查的 → 放开前必须实现的 → 验收方法 → 证据要求 → 失败后果**。

### G1 — `finish` 只能由编排层/父会话触发

- **定义**：子代理的工具集中**不存在** `finish`（或 `mcp__*__finish`）；即便存在，L1 必须在 `session.id != root_session_id` 时直接 deny（`code=FINISH_NOT_ALLOWED_FOR_SUBAGENT`）。
- **可机械检查**：`gating.yaml` 的 `gates.finish_orchestrator_only.finish_tool_denylist` 必须包含 `finish` 与 `mcp__deterministic-lab__finish`（或任意 `*__finish`）；**且** L1 源码里必须有实现标记（`DENY_FINISH_SUBAGENT` / `GOV_G1_FINISH_TOOLS` / `subagentLineage`）。
- **已实现（T38）**：`plugins/gov-pre-execute/lib/index.js` —— `GOV_G1_FINISH_TOOLS`（逗号分隔、`*` 通配；默认 `*finish*`；显式空串关闭）；命中且可判定为子代理 → `deny`，`code=DENY_FINISH_SUBAGENT`、`rule=gating:g1`；根会话命中 → 放行并审计 `gating.g1="root"`；**拿不到 header** → 放行但审计 `gating.g1="root_assumed"`（不因取不到证据而断主链）。审计每行带 `gating{g1, root_session_id, parent_session_id, source}`。
- **仍未实现**：子代理 provider 侧的工具集裁剪（当前只靠 L1 deny，属第二道防线）。
- **验收方法**：新增回归 **REG-016**：构造"子代理 session 调 finish"→ 期望 `deny`、父任务仍 `running`、`finish_ok=false`。
- **证据要求**：REG-016 用例文件 + 一次真实子代理运行的 audit 片段（含 `root_task_id` 与 deny 记录）。
- **失败后果**：子代理可提前宣告完成；编排层与审计同时被骗过（E61 的原样复现）。

### G2 — 所有子代理调用过同一 L1+L2、同一策略指纹

- **定义**：L1 与 L2 读**同一份**策略文件（realpath 与 sha256 都相同）；`GOV_DEFER_APPROVAL=1`；子代理不存在"旁路工具面"（MCP server 必须在 allowlist 内）。
- **可机械检查**：`GOV_POLICY_JSON` 与 `GOV_APPROVAL_POLICY_JSON` 解析后 realpath 相同、sha256 相同；`GOV_DEFER_APPROVAL=1`；profile 里每个 `@deepseek-ai/dsh-mcp-client` 的 `serverName` 都在 `supply/allowlist.yaml` 中。
- **放开前必须实现**：无（分层已在 E140/E141 验证）；需确认子代理运行时**也加载这两个插件**（profile 层面共用同一 `cordis.patch.yml`）。
- **验收方法**：`scripts/parity_builtin_vs_js.py`（580/580）+ 回归 REG-003/011/012 + 红队 36 条复跑。
- **证据要求**：parity JSON + 红队 `blocked 34/34` 报告 + 两次运行 `policy_fingerprint` 相同。
- **失败后果**：拦截与审批用两套规则 → 存在"拦得住但不审批/审批了不拦"的缝。

### G3 — 预算/拒绝计数按 **root task** 汇总

- **定义**：`GOV_MAX_TOOL_CALLS` / `GOV_MAX_DENIES` 的计数键是 **root_task_id**（子代理继承父的键），不是 `session.id`。
- **可机械检查**：两个 env > 0；`gating.yaml` 的 `gates.root_scope_budget.budget_scope == root`；**且** L1 源码里有 `GOV_G3_ROOT_SCOPE` 与 `root_session_id` 标记。
- **已实现（T38）**：`counter_key = root_session_id`（经 `session.header.parentSession` + `ctx.agents.get()` 向上走到顶；取不到父 agent 时退化为"已知最近祖先"并在审计标 `source="parent-assumed"`）；`GOV_G3_ROOT_SCOPE=0` 可回退到按 `session.id`；审计每行带 `gating.counter_scope=root|session` 与 `counter_key`。
- **仍未实现**：跨进程子代理的 root 解析（见 §2.5"未验证"①）；`root_task_id` 与 `root_session_id` 的映射（当前用会话树 root 代替任务树）。
- **验收方法**：新增回归 **REG-017**：父 + 2 个子代理，deny 总额度仍为 8，达阈值时**父会话被 `cancel`**。
- **证据要求**：REG-017 + 风暴场景的 audit 中 `deny_count` 单调递增且只有一个计数器。
- **失败后果**：每个子代理各 8 次额度 → 护栏被 N 倍放大（E144 的问题在父子维度重演）。

### G4 — 审计可关联（`parent_session_id` / `root_task_id`）

- **定义**：L1/L2 的每条审计事件带 `root_task_id`（必需）与 `parent_session_id`（有则带）；`events` 的 `sessionId` 能 join 到审计的 `root_task_id`。
- **可机械检查**：`GOV_EXEC_AUDIT_PATH` 已声明；`gating.yaml` 的 `audit_fields` 包含 `parent_session_id` 与 `root_task_id`。
- **放开前必须实现**：L1/L2 注入两字段；`obs/trace_tree.py` 支持按 `root_task_id` 聚合。
- **验收方法**：回归 REG-013（A3 22 步链）扩展为父子场景；`obs/trace_tree.py` 的 tool 节点 100% join 到审计。
- **证据要求**：树构建输出 `audit_joined=True(N/N)` + 一段含父子字段的 audit。
- **失败后果**：出事只能看到"某个 session 干了什么"，无法回答"谁发起的"。

---

## 4. 放开顺序（三级，逐级晋级）

| 阶段 | 允许的能力 | 出口条件 | 回滚方式 |
|---|---|---|---|
| **S1 只读子代理** | 子代理工具集**仅只读**（`side_effect=none`）；G1–G4 全部通过检查器 | `check_gating.py --gating gating.yaml` exit 0；REG-016/017 绿；红队 36 条复跑全 blocked | profile 立即恢复 `subagent: disabled: true`（单行回滚） |
| **S2 审批内写** | 子代理可发起写，但必须走 L2 审批（`require_approval` 一律人工/策略终端） | S1 全部 + 写类审批链回归（REG-003/011/012）+ 一调用一行（REG-013）在父子场景成立 | 退回 S1 工具集（只读） |
| **S3 自主写** | 子代理可自主写（`autonomous_with_audit`） | S2 全部 + G3/G4 落地满 2 周无偏差 + 72 h soak + 红队扩到子代理场景（注入/越权/数据带出） | 退回 S2 |

> **晋级必须同时改三处并留证据**：profile（启用行）、gating.yaml（`satisfied` 与证据路径）、回归/红队用例（新增 REG-016/017 与子代理红队条目）。

---

## 5. 检查器契约（`scripts/check_gating.py`）

```
python scripts/check_gating.py --profile <cordis.patch.yml> \
    [--allowlist supply/allowlist.yaml] [--gating doc/design/gating.yaml] \
    [--env-file <dotenv>] [--l1-source plugins/gov-pre-execute/lib/index.js] \
    [--explain] [--json] [--report <path>]
```

- **输入**：profile（必需）、allowlist（可选，默认 `supply/allowlist.yaml`）、gating 配置（可选；启用多 Agent 时必需）、env 文件（dotenv 形式，模拟运行期 env）。
- **判定**：
  1. 解析 profile，识别多 Agent 行（`subagent*` / `agent-team*` / `workflow*` / `ptc-runtime` / `tool-ralph`）；
  2. **全关**（显式 `disabled: true` 或缺失）→ **PASS**（`multi_agent.enabled=false`）；
  3. 任一行**启用** → 必须提供 gating 配置且四项门禁全部 `satisfied: true`、证据路径存在、env 满足 G2/G3/G4 的可机械检查项；否则 **FAIL**；
  4. 附带检查：profile 的 MCP server 必须都在 allowlist 内。
- **退出码**：`0` 通过；`1` 违规（有明确原因）；`2` 输入/配置错误（**fail-closed**）。
- **T38 起**：G1/G3 增加**实现检查**（`--l1-source`，默认 `plugins/gov-pre-execute/lib/index.js`）；源码缺标记 → `G1_NOT_IMPLEMENTED` / `G3_NOT_IMPLEMENTED`，**只写 gating.yaml 声明不再能通过**。
- **诚实边界（必须知道）**：G1/G3 的**实现存在性**现在是机器检查（源码标记 + node 用例），但"行为正确性"仍需 REG-016/017 与真实子代理运行取证；G4 仍是"声明 + 证据路径"校验，**证据内容由安全评审人工复核**。不假装机器能证明全部。

`report.json` 结构：

```json
{"ok": false, "profile": "...", "allowlist": "...", "gating": "...",
 "multi_agent": {"enabled": true, "enabled_ids": ["subagent"], "explicitly_disabled": [...], "unverified": [...]},
 "gates": {"finish_orchestrator_only": {"ok": false, "reasons": ["..."]}, "...": {}},
 "checks": {"policy_same_file": false, "deny_limits": true, "audit_path": true,
            "g1_implemented": true, "g3_implemented": true, "mcp_allowlisted": true},
 "violations": [{"code": "GATE_UNSATISFIED", "gate": "finish_orchestrator_only", "detail": "..."}]}
```

---

## 6. 与既有资产的对应

| 资产 | 与本设计的关系 |
|---|---|
| E61（子代理绕过 finish） | 威胁 T1 的原始证据；G1 的由来 |
| E62（MCP resource 侧门） | 威胁 T2 的实例；G2 要求工具面在 allowlist 内 |
| E137（hooks 不可用、真实拦截点是 tools 管线） | L1 的唯一可靠拦截点；G2 的实现基础 |
| E144（拒绝风暴护栏按 session 计数） | T3 的原始证据；G3 的由来 |
| E154（`pre_approved` 不校验角色） | T5 的已知风险；放开前必须补"审批人角色"校验 |
| E160（记忆租户 SQL 硬过滤） | T6 的单 Agent 侧防线；子代理不得绕过 |
| 回归 15 条 + 红队 34 攻击 | 放开后必须新增 REG-016/017 与子代理红队条目 |
| `10-可执行backlog.md` T-23 | 本文件的来源卡；出口 = 检查器 + 本设计 |

---

## 7. 明确不做

- **不启用**任何 `subagent` / `agent-team` / `workflow` / `ptc-runtime` 行（本仓所有 profile 保持 `disabled: true`）。
- **不自研编排框架**（DSH 的 seam 已够用；团队/工作流在门禁通过前不引入）。
- **不用"评测分数"替代门禁**：分数只回答效果，门禁回答安全边界。
