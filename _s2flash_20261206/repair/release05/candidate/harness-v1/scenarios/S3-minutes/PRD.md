# S3 会议纪要 PRD v0

| 项 | 值 |
|---|---|
| 场景编号 | **S3**（映射 eval-v1 场景 `minutes`） |
| 版本 / 日期 | v0 / 2026-11-27 |
| 状态 | C1–C5 已落地；C6 回填实测（见 §6.1）与最终报告 |
| 优先级 | 次优先（责任人召回 1.000、期限召回 0.972；决议召回 0.782 未达标） |
| 契约 | [S3.schema.json](../contracts/S3.schema.json) |
| 模板 | [S3-minutes.v0.md](../templates/S3-minutes.v0.md) |
| Prompt | [S3-minutes.v0.md](../prompts/S3-minutes.v0.md) |
| 口径来源 | `workspace/eval-v1/scoring.md` §2 `minutes`；`reports/summary_onepager.md` §2/§3 |
| 数据 | 合成会议记录（文本，不含录音）；不使用真实会议/人员数据 |

## 1. 场景一句话与用户角色

**一句话**：起草人贴入会议记录文本（含发言人、时间戳，≤8000 字）与参会名单，系统抽取议题/决议/责任人/期限与待办，渲染三段式纪要并做一致性校验；审核人逐项确认后批准或结构化驳回；起草人修订出新 revision，最终定稿。

| 角色 | 系统角色 | 能做什么 | 不能做什么 |
|---|---|---|---|
| 起草人 | `clerk` | 新建、提交、修订、回退、定稿自己的任务 | 审批自己的任务 |
| 审核人 | `reviewer` | 查看本租户任务、批准/驳回（非提交人） | 修改正文；自审 |
| 管理员 | `admin` | 同审核人；可查看全部；可定稿 | 自审；绕过状态机 |

## 2. 输入契约、输出契约、失败语义

### 2.1 输入（`S3.schema.json` 的 `input`）

```json
{
  "meeting_title": "××县2026年重点项目推进工作会议",
  "meeting_time": "2026年11月20日 14:30",
  "meeting_place": "县政府三楼会议室",
  "host": "李××",
  "attendees": [
    {"name": "李××", "role": "副县长"},
    {"name": "王××", "role": "县发展改革局局长"}
  ],
  "transcript": "李××：…… \n王××：……",
  "notes": "可选"
}
```

约束：`transcript` 1–8000 字；`attendees` 1–50 人且必须给出姓名；`meeting_title/meeting_time` 必填；不做说话人分离/ASR，输入已是文本。

### 2.2 输出（`S3.schema.json` 的 `output`）

- `minutes_md`：三段式纪要（会议信息、议题、决议、待办事项），由模板渲染；
- `topics[]`：议题文本（可选；渲染时优先用模型抽取，缺省用会议标题+记录摘要兜底）；
- `decisions[]`：决议文本；
- `action_items[]`：`task / owner / deadline` 三要素；
- `attendees[]`：参会人姓名；
- `consistency`：`{ok, violations[]}`，至少校验"责任人 ∈ 参会名单"和"期限可解析为日期"；
- `validation`：`{ok, issues[]}`。

`minutes.md` 经网关 `scenario.write_artifact` 写盘并读回复核；落款/成文日期不需要。

### 2.3 失败语义

| 情况 | 行为 |
|---|---|
| 输入不满足 schema（如 transcript 超长） | 422 `schema_invalid`，不创建任务 |
| 引擎不可达/超时/5xx | 502 `upstream_unavailable`，不创建任务 |
| 模型输出不是合法 JSON | **仍创建任务与 revision**，`validation.ok=false`（issue `parse_error`），把原文存为草案，审核人驳回 `格式不合规` |
| 责任人不在参会名单 / 期限不可解析 | `consistency.ok=false`，审核人应驳回 `事实错误`（或 `要素缺失`），修订后复审 |
| 网关写文件失败/读回不一致 | 500 `internal`，不产生 revision |
| 状态机不允许 | 409 `state_conflict`；自审 403 |

**硬原则**：模型声称"已整理完整"不算数——`consistency` 由程序独立计算；纪要必须经审核人批准才可定稿。

## 3. 人审点：审什么、谁审、驳回原因

### 3.1 流程

与 S2 同一状态机：`draft → pending_review → approved → final`；驳回 `rejected → revise → draft(rev+1)`；超时 `expired → resubmit`。提交人与审核人必须不同。

### 3.2 检查单

| # | 检查项 | 手段 | 不通过时 |
|---|---|---|---|
| 1 | 责任人必须在参会名单内 | 程序（逐字匹配 `attendees[].name`） | 驳回 `事实错误` |
| 2 | 期限必须可解析为日期 | 程序（`YYYY-MM-DD` / 中文日期 / `M月底` 等价写法） | 驳回 `要素缺失`/`事实错误` |
| 3 | 待办三要素齐全（事项/责任人/期限） | 程序 + 人工 | 驳回 `要素缺失` |
| 4 | 决议是否会议明确形成 | **人工确认**（见下） | 驳回 `事实错误`；口径问题用 `口径不符` |
| 5 | 三段式结构与会议信息 | 程序（模板渲染保证）+ 人工核对 | 驳回 `格式不合规` |

**特别注意**：决议抽取的 eval-v1 基线召回只有 **0.782**（目标 0.85，未达标）。因此 **决议抽取是辅助，必须由审核人逐条人工确认**；系统不得把模型决议直接当会议结论，也不得自动分发。

### 3.3 驳回原因枚举（固定）

`要素缺失` / `格式不合规` / `事实错误` / `引用不实` / `口径不符` / `其他`（"其他"必填文本）。批准可不带原因码；驳回必须带。

## 4. 回退语义

- **修订（revise）**：`draft`/`rejected` 下创建 `revision+1`，`parent_revision=当前 head`；旧版保留；驳回意见进入修订 prompt。
- **回退（restore）**：`draft`/`rejected` 下回退到更早 revision；新 revision 正文=目标版，`parent_revision=目标版`，`restored_from=原 head`；审计 `revision.restored`。
- **定稿（final）**：纪要正文不可编辑；要改只能 `revise` 新 revision 起新周期，旧 final 快照保留。
- **丢什么/留什么**：所有 revision、决议/待办结构化输出、校验结果、审批历史、审计链都保留；不物理删除。

## 5. 不做什么

- ❌ ASR / 录音转写 / 说话人分离（输入已是文本）；
- ❌ 多会议合并、跨会议追踪、自动生成会议通知/督办单；
- ❌ 自动分发纪要、自动指派待办；
- ❌ 把模型决议当权威结论（基线 0.782 未达标，必须人工确认）；
- ❌ RAG / 向量库 / 知识库；
- ❌ OA / SSO 对接、真实会议数据、外网调用；
- ❌ 扩展到 17 个场景；
- ❌ 用 judge 分数或降低阈值"通过"验收。

## 6. 验收指标与口径来源

**口径以 `workspace/eval-v1/scoring.md` §2 `minutes` 为准，不新增主观分、不改阈值。**

| 指标 | 口径 | eval-v1 基线（test 100） | 本任务出口 |
|---|---|---|---|
| 决议 F1 | 金标决议与输出决议语义匹配 F1（目标 ≥0.85） | **0.782（代理召回，未达标）** | **不作硬门禁**；e2e 用 `det_minutes` 报单样本数字；决议必须人工确认 |
| 行动项 F1 | 三要素部分匹配计分（目标 ≥0.85） | 见 scoring.md §2 | e2e 报责任人/期限/事项匹配；单样本，不声称达标 |
| 责任人/期限准确率 | owner 与 deadline 均正确的行动项占比（目标 ≥0.95） | **1.000 / 0.972（达标）** | e2e 用 `det_minutes` 复算；责任人另由一致性校验硬拦（必须在参会名单） |

复算方式：`scenarios/validators.py` 只读导入 `eval-v1/scripts/score.py` 的 `det_minutes`；deadline 等价写法按 scoring.md §2 的规则（`2026-10-31` / `10月底` / 中文日期等）。所有实测数字标注"单样本、合成数据、非基线"。

### 6.1 C5 实测回填（单样本、合成数据、非基线）

| 指标 | C5 真引擎 | C5 mock | 说明 |
|---|---|---|---|
| `det_minutes.owner_recall` | **1.0** | 1.0 | 责任人逐字；一致性另硬拦 |
| `det_minutes.deadline_recall` | **1.0** | 1.0 | |
| `det_minutes.decisions_recall` | **0.667** | 1.0 | **低于 0.85；未下调阈值**；决议仍需人工确认 |
| `consistency.ok` | true | true | 参会人/责任人/期限 |
| final | r1；approve r1 | r1 | 真引擎首次校验通过 |

真引擎 S3 的 0.667 与基线 0.782 都低于 0.85；本任务**不据此声称决议抽取达标**。证据：[c5-real-003/summary.json](../../runs/e2e/c5-real-003/summary.json)、[c5-mock-002/summary.json](../../runs/e2e/c5-mock-002/summary.json)。

## 7. 已知风险

1. **决议召回未达标**：`summary_onepager.md` §2 决议召回 **0.782**（目标 0.85）；§3.1 的审校短板与本场景无关但同样说明"不能只看模型自述"。→ 决议必须人工确认，不自动分发。
2. **责任人/期限达标但有前提**：1.000/0.972 是在合成/标注语料上、owner 逐字一致口径；真实姓名别名（"王局" vs "王××"）会掉点，一致性校验会拦下并要求修订。
3. **ASR 噪声未处理**：本场景只收文本，不接录音；同音错字/断句问题不在 v0 范围。
4. **期限写法多样**：`月底`/`本周五`/`待定` 等需要规范化；不可解析一律交人工，不猜。
5. **数据与标注限制**：§3.4 机器双路标注（最低 κ 0.696），不等于人工标注质量；全部合成，不外推真实会议效果。
6. **单样本**：e2e 是流程证据，不是质量基线；不据此声称"纪要能力达标"。

## 8. 与其它场景/文档的关系

- 状态机、角色矩阵、双审计链：见 [../README.md](../README.md) 与 `review/README.md`（C2 落地）；
- 评测总口径：`C:/Users/ASUS/Desktop/workspace/eval-v1/scoring.md`（只读引用；实际路径以 `GOV_EVAL_V1_DIR` 为准）；
- 方向依据：`workspace/tasks/experiment-log.md` E131（2–3 场景收敛、评测先行、数据边界）。
