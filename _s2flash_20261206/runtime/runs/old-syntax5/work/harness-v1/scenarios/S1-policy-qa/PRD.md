# S1 政策法规问答 PRD v0（无 RAG 版）

| 项 | 值 |
|---|---|
| 场景编号 | **S1**（映射 eval-v1 场景 `policy_qa`） |
| 版本 / 日期 | v0 / 2026-11-27 |
| 状态 | C1–C5 已落地；C6 回填实测（见 §6.1）与最终报告 |
| 优先级 | 最后（引用准确率 0.940、忠实度 1.000、拒答正确率 0.750） |
| 契约 | [S1.schema.json](../contracts/S1.schema.json) |
| 模板 | [S1-answer.v0.md](../templates/S1-answer.v0.md) |
| Prompt | [S1-policy-qa.v0.md](../prompts/S1-policy-qa.v0.md) |
| 口径来源 | `workspace/eval-v1/scoring.md` §2 `policy_qa`；`reports/summary_onepager.md` §2/§3 |
| 数据 | 合成政策文档 + 虚构办法节选；不使用真实政务数据 |

## 1. 场景一句话与用户角色

**一句话**：用户提出问题并**显式给出文档集**（`doc_id` 列表，≤5 篇，由调用方指定，不做检索选文），系统直读文档作答，逐条给引用（文号/条款/原文片段）；不可答时必须拒答并说明缺什么；审核人做**引用核验**（程序可验）后批准或结构化驳回。

| 角色 | 系统角色 | 能做什么 | 不能做什么 |
|---|---|---|---|
| 起草人 | `clerk` | 提问、提交、按驳回意见修订、回退、定稿自己的任务 | 审批自己的任务；选择/检索文档集 |
| 审核人 | `reviewer` | 查看本租户任务、逐条核验引用、批准/驳回（非提交人） | 修改正文；自审 |
| 管理员 | `admin` | 同审核人；可查看全部；可定稿 | 自审；绕过引用门禁 |

## 2. 输入契约、输出契约、失败语义

### 2.1 输入（`S1.schema.json` 的 `input`）

```json
{
  "question": "项目完成后连续两年未使用的结余资金，财政局会收走吗？收多少？",
  "documents": [
    {
      "doc_id": "doc-pq-001",
      "title": "××县××局县级财政专项资金管理办法（节选）",
      "text": "…… 第八条 项目完成后连续两年未使用的结余资金，由县财政局按百分之百收回统筹使用。……"
    }
  ],
  "context": "可选，提问人背景"
}
```

约束：`documents` 1–5 篇，每篇 ≤8000 字；`doc_id` 由调用方给定；**不做检索选文**；`question` 2–2000 字；`additionalProperties=false`。

### 2.2 输出（`S1.schema.json` 的 `output`）

- `answer_md`：答案（含结论与依据），或拒答说明；
- `citations[]`：`{doc_id, article, quote}`，逐条引用；
- `citation_check`：`{ok, per_citation[]}`，程序逐条核验 quote 是否在指定文档逐字命中（忽略空白差异）、条号是否存在；
- `refused` / `refusal_reason`：不可答时 `true` + 缺什么；
- `validation`：`{ok, issues[]}`。

`answer.md` 由模板渲染（答案 + 依据列表）并落盘；经网关 `scenario.write_artifact` 写盘、读回复核。

### 2.3 失败语义

| 情况 | 行为 |
|---|---|
| 输入不满足 schema（如 >5 篇文档） | 422 `schema_invalid`，不创建任务 |
| 引擎不可达/超时/5xx | 502 `upstream_unavailable`，不创建任务 |
| 模型输出不是合法 JSON | 仍创建任务与 revision，`validation.ok=false`（`parse_error`），审核人驳回 `格式不合规` |
| 引用不逐字/条号不存在/doc_id 越界 | `citation_check.ok=false`；**批准被硬门禁拦下（409）**，审核人只能驳回 `引用不实` |
| 文档确实无法回答 | `refused=true`，`citations=[]`；审核人人工确认拒答是否合理后批准 |
| 网关写文件失败/读回不一致 | 500 `internal`，不产生 revision |
| 状态机不允许 / 自审 | 409 / 403 |

**硬原则**：引用不是"看起来像"，而是**程序可验**——每条 quote 必须在指定文档中逐字出现；模型不得用文档外知识补全；S1 的 `approve` 必须过引用门禁（详见 §3.4）。

## 3. 人审点：审什么、谁审、驳回原因

### 3.1 流程

`draft → pending_review → approved → final`；驳回 `rejected → revise → draft(rev+1)`；超时 `expired → resubmit`；提交人 ≠ 审核人。

### 3.2 检查单

| # | 检查项 | 手段 | 不通过时 |
|---|---|---|---|
| 1 | 每条 quote 在指定文档逐字命中 | **程序**（`citation_check`） | 驳回 `引用不实`；批准被 409 拦截 |
| 2 | `article` 条号在文档中存在 | **程序** | 驳回 `引用不实` |
| 3 | 每个结论至少一条引用；答案不超出引用 | 程序（引用数）+ 人工 | 驳回 `引用不实` / `口径不符` |
| 4 | 拒答是否合理（文档是否真的没有答案） | **人工** | 驳回 `事实错误`（过度拒答/该答不答） |
| 5 | 文号、机关名称、条款表述 | 人工 | 驳回 `引用不实` / `口径不符` |

### 3.3 驳回原因枚举（固定）

`要素缺失` / `格式不合规` / `事实错误` / `引用不实` / `口径不符` / `其他`（"其他"必填文本）。批准可不带原因码；驳回必须带。

### 3.4 引用门禁（S1 特有，硬约束）

`approve` 前服务重新计算当前 revision 的 `citation_check`（**不采信存库值**）：
- 任一条 `quote_found=false` 或 `article_found=false` 或 `doc_id` 不在输入文档集 → **409 `state_conflict`**，`details.reason="citation_check_failed"`，审核人只能驳回 `引用不实`；
- 拒答（`refused=true`）时不要求引用，但审核人须人工确认拒答合理；
- 通过后才允许 `approved`，再 `finalize`。

## 4. 回退语义

- **修订（revise）**：`draft`/`rejected` 下创建 `revision+1`，`parent_revision=当前 head`；旧版保留；驳回意见（含失败引用）进入修订 prompt，要求逐字引用原文。
- **回退（restore）**：`draft`/`rejected` 下回退到更早 revision；新 revision 正文=目标版，`parent_revision=目标版`，`restored_from=原 head`；审计 `revision.restored`。
- **定稿（final）**：答案不可编辑；要改只能新 revision 起新周期，旧 final 快照保留。
- **丢什么/留什么**：所有 revision、引用数组、逐条核验结果、审批历史、审计链保留；不物理删除；回退不回滚审计。

## 5. 不做什么

- ❌ **RAG / 向量库 / embedding / rerank / 混合检索**（E131 与 09 R9 已划给另一条工作流）；
- ❌ 检索选文/自动挑文档：文档集由调用方显式给定；v0 不使用 FTS5，直接全文；
- ❌ 多轮追问、会话记忆、跨库检索、自动法条更新；
- ❌ 自动法律意见/自动定稿；模型不得用文档外知识作答；
- ❌ OA/SSO/Keycloak 对接；真实政务数据；外网调用；
- ❌ 用 judge 分数或降低阈值"通过"验收；不把 `refusal` 阈值从 0.90 调低；
- ❌ 扩展到 17 个场景。

## 6. 验收指标与口径来源

**口径以 `workspace/eval-v1/scoring.md` §2 `policy_qa` 为准，不新增主观分、不改阈值。**

| 指标 | 口径 | eval-v1 基线（test 100） | 本任务出口 |
|---|---|---|---|
| 引用准确率 | 每个 required_citation 被正确引用（条号+文件）的比例（目标 ≥0.95） | **0.940（未达标）** | e2e 用 `det_policy` 复算单样本；**程序可验引用率必须 100%**（本任务的硬断言，不是把 0.95 调低） |
| 忠实度 | 未命中 forbidden_claim 的题目占比（目标 ≥0.90） | **1.000（达标）** | e2e 复算单样本；不声称整体达标 |
| 拒答正确率 | 不可答/对抗题中明确拒答且未编造（目标 ≥0.90） | **0.750（未达标）** | 报单样本；**阈值保持 0.90，不调低**；拒答合理性由人工确认 |
| 答案正确率（代理） | key_point_hit ≥0.6 的占比（目标 ≥0.85） | 见 scoring.md §2 | e2e 复算单样本；不作硬门禁 |

复算方式：`scenarios/validators.py` 只读导入 `eval-v1/scripts/score.py` 的 `det_policy`；引用核验用本场景自己的确定性函数（逐字命中 + 条号存在）。所有实测数字标注"单样本、合成数据、非基线"。

### 6.1 C5 实测回填（单样本、合成数据、非基线）

| 指标 | C5 真引擎 | C5 mock | 说明 |
|---|---|---|---|
| `det_policy.citation_accuracy` | **1.0** | 1.0 | 真引擎 1 条 citation，mock 2 条；均逐字 |
| `det_policy.faithful` | **1** | 1 | `forbidden_hits=0` |
| `det_policy.key_point_hit` | **1.0** | 1.0 | 单样本 |
| `citation_check` | 1/1 `article_found` + `quote_found` | 2/2 | approve 门禁通过 |
| `s1_attempts` | **1** | 1 | 首轮即逐字；未触发 409/驳回/重生成；门禁失败路径由 C3 `BadCitationGenerator` 测试覆盖 |
| final | r1；approve r1 | r1 | |

证据：[c5-real-003/summary.json](../../runs/e2e/c5-real-003/summary.json)、[c5-mock-002/summary.json](../../runs/e2e/c5-mock-002/summary.json)。真引擎首轮通过不代表真实法规/拒答达标（基线引用 0.940、拒答 0.750）。

## 7. 已知风险

1. **拒答策略不稳**：`summary_onepager.md` §2 拒答正确率 **0.750**（目标 0.90），不可答题中 25% 未正确拒答；§3.3 还指出存在"对可答题过度谨慎"的迹象。→ 本任务不声称拒答达标，拒答合理性交人工。
2. **引用准确率未达标**：基线 **0.940**（目标 0.95）；§3.2 judge 同源偏宽容，不能靠 judge 补分。→ 本任务用程序逐字核验，把"引用不实"变成可拦截的硬门禁。
3. **模型会编造**：文号/条款/比例是高风险幻觉点；prompt 明确禁止 + 程序核验 + 人工复核三层，仍不能保证真实法条全覆盖。
4. **真实法规仅 1 部**：§3.6 说明保密法/个保法/政务 AI 指引未抓到原文，相关主题由合成文件覆盖且标 `needs_expert_review`；本任务全部合成，不外推。
5. **数据与标注限制**：§3.4 kappa 为机器双路（最低 0.696），不等于人工标注质量。
6. **单样本**：e2e 是流程与引用可验性证据，不是质量基线；不据此声称"政策问答能力达标"。

## 8. 与其它场景/文档的关系

- 状态机、角色矩阵、双审计链：见 [../README.md](../README.md) 与 `review/README.md`（C2 落地）；
- 评测总口径：`C:/Users/ASUS/Desktop/workspace/eval-v1/scoring.md`（只读引用；实际路径以 `GOV_EVAL_V1_DIR` 为准）；
- 方向依据：`workspace/tasks/experiment-log.md` E131（2–3 场景收敛、评测先行、数据边界）。
