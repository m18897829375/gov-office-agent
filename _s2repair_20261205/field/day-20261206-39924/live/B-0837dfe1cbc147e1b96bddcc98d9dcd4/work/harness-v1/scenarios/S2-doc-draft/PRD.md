# S2 公文初稿 PRD v0

| 项 | 值 |
|---|---|
| 场景编号 | **S2**（映射 eval-v1 场景 `doc_draft`） |
| 版本 / 日期 | v0 / 2026-11-27 |
| 状态 | C1–C5 已落地；C6 回填实测（见 §6.1）与最终报告 |
| 优先级 | 第一优先（评测基础最好：格式 0.963、要素覆盖 0.722） |
| 契约 | [S2.schema.json](../contracts/S2.schema.json) |
| 模板 | [S2-notice.v0.md](../templates/S2-notice.v0.md)、[S2-request.v0.md](../templates/S2-request.v0.md)、[S2-report.v0.md](../templates/S2-report.v0.md) |
| Prompt | [S2-doc-draft.v0.md](../prompts/S2-doc-draft.v0.md)、[S2-doc-draft.body.v0.md](../prompts/S2-doc-draft.body.v0.md) |
| 口径来源 | `workspace/eval-v1/scoring.md` §2 `doc_draft`；`reports/summary_onepager.md` §2/§3 |
| 数据 | 合成数据 + 虚构参考材料；不使用真实政务数据 |

## 1. 场景一句话与用户角色

**一句话**：起草人给出文种与要素表（可选参考材料 ≤3 篇），系统按公文模板装配并生成初稿；审核人按检查单批准或结构化驳回；起草人修订出新 revision，审核人批准后由起草人定稿。

| 角色 | 系统角色 | 能做什么 | 不能做什么 |
|---|---|---|---|
| 起草人 | `clerk` | 新建、提交、修订、回退、定稿自己的任务；查看自己的轨迹/审计 | 审批自己的任务；查看他人正文 |
| 审核人 | `reviewer` | 查看本租户任务、批准/驳回（必须非提交人） | 修改正文；自审 |
| 管理员 | `admin` | 同审核人；可查看全部；可定稿 | 自审；绕过状态机 |

支持文种：**通知 / 请示 / 报告**（v0 只做这三种，不扩）。

## 2. 输入契约、输出契约、失败语义

### 2.1 输入（`S2.schema.json` 的 `input`）

```json
{
  "doc_type": "通知",
  "elements": {
    "issuing_agency": "××县发展改革局",
    "main_recipient": "××县各乡镇人民政府",
    "subject": "做好2026年度重点项目申报工作",
    "basis": ["《××县政府投资项目管理办法》第十二条"],
    "deadline": "2026年12月20日前",
    "contact": {"name": "王××", "phone": "0871-12345678"},
    "copy_to": ["××县财政局"]
  },
  "references": [
    {"doc_id": "ref-001", "title": "《××县政府投资项目管理办法》（节选）", "text": "第十二条 …"}
  ]
}
```

约束：`doc_type` 三选一；`issuing_agency / main_recipient / subject` 必填；`references` ≤3 篇、每篇 ≤8000 字；`doc_id` 只允许字母数字下划线短横线；`additionalProperties=false`。

API 级选项（不属于业务输入 schema）：`assemble`（默认 `true`）。`false` 表示保存**模型原文**、跳过模板装配，用于演示/边界；`true` 表示按模板装配后落稿。

### 2.2 输出（`S2.schema.json` 的 `output`）

- `draft_md`：最终落稿文本（`draft.md` 落盘，经网关 `scenario.write_artifact` 写入并读回复核）；
- `elements_table`：逐项要素及是否在文中出现；
- `format_check`：eval-v1 `det_draft` 口径的格式四要素（标题/主送/日期/署名）+ 模型原文是否合格 + 装配修复项；
- `assembly`：是否装配、装配说明、中文成文日期；
- `validation`：`{ok, issues[]}`，issue code 固定枚举（`missing_element` / `missing_contact_block` / `format_invalid` / `parse_error` / `other` 等）。

`draft.docx` **不在 v0 范围**；正文以 Markdown 交付。

### 2.3 失败语义

| 情况 | 行为 |
|---|---|
| 输入不满足 schema | 422 `schema_invalid`，不创建任务 |
| 引擎不可达/超时/5xx | 502 `upstream_unavailable`，不创建任务；请求仍进 `requests.jsonl` |
| 模型输出可解析但校验不通过 | **仍创建任务与 revision**，`validation.ok=false`；草案可被审核人驳回，起草人可修订 |
| 网关写文件失败/读回不一致 | 500 `internal`，任务保留、不产生 revision；修好后可重试修订 |
| 状态机不允许（如未批准先定稿） | 409 `state_conflict` |
| 审核人 = 提交人 | 403 `policy_denied`，`details.reason="self_review_denied"` |

**硬原则**：工具自报成功不算成功——`draft.md` 必须由网关独立读回、摘要一致才算提交；模型不得编造文号/条款/联系方式。

## 3. 人审点：审什么、谁审、驳回原因

### 3.1 流程

`draft --submit--> pending_review --approve--> approved --finalize--> final`；`pending_review --reject--> rejected --revise--> draft(revision+1)`；`pending_review --timeout--> expired --resubmit--> pending_review`。

提交人 = 起草人；审核人必须与提交人不同（按 `user_id` 判定，不按角色）。审批单落库 `reviewer_id / role / decided_at / reason_code / reason_text`。

### 3.2 检查单

| # | 检查项 | 手段 | 不通过时 |
|---|---|---|---|
| 1 | 格式四要素：标题、主送、成文日期、署名 | 程序（eval-v1 `det_draft`） | 驳回 `格式不合规` |
| 2 | 要素齐全：发文机关、主送、事由、依据、时限、联系方式 | 程序（逐项子串 + 联系方式标准块） | 驳回 `要素缺失` |
| 3 | 依据引用：文号/条款须来自参考材料，不得编造 | 程序（引用核验）+ 人工 | 驳回 `引用不实` |
| 4 | 事实与口径：项目名称、金额、时限、对象 | 人工 | 驳回 `事实错误` / `口径不符` |
| 5 | 文种规范：如请示应一文一事、不得多头主送 | 人工（公开条例口径） | 驳回 `格式不合规` |

v0 分工（**已知边界**）：模型只写正文/全稿，**主送、落款、成文日期、标准联系方式块由装配器从要素表生成**；模型 prompt 明确禁止生成联系方式，避免编造电话。`assemble=false` 的未装配稿会被检查单第 2 项拦下——这正是 e2e 演示"审核拦截"的确定性来源，不是伪造模型缺陷。

### 3.3 驳回原因枚举（固定）

| `reason_code` | 典型场景 | 是否必填文本 |
|---|---|---|
| `要素缺失` | 缺主送/时限/联系方式等 | 建议填 |
| `格式不合规` | 标题/文种/主送/日期不合规；请示一文多事 | 建议填 |
| `事实错误` | 项目名称、金额、对象错误 | 建议填 |
| `引用不实` | 编造文号、条款、原文不符 | 建议填 |
| `口径不符` | 与本单位/上级口径不一致 | 建议填 |
| `其他` | 以上之外 | **必填** |

批准可不带原因码；驳回必须带原因码。原因码是**唯一结构化判据**，自由文本只作补充。

## 4. 回退语义

- **修订（revise）**：在 `draft` 或 `rejected` 下创建 `revision+1`，`parent_revision = 当前 head`；旧 revision 原样保留；驳回意见会进入修订 prompt；修订一律重新装配（`assemble=true`）。
- **回退（restore）**：只允许在 `draft`/`rejected` 下，回退到更早的 revision；新 revision 的正文 = 目标 revision 正文，`parent_revision = 目标 revision`，`restored_from = 原 head`；审计记 `revision.restored`（from/to/source）。
- **定稿（final）**：`final` 的正文不可编辑；旧的已驳回/已批准 revision 全部保留。若定稿后要改，只能 `revise` 创建新 revision 并进入新的 `draft → pending_review → approved → final` 周期，**旧 final 快照不被覆盖**。
- **丢什么/留什么**：不物理删除任何 revision；被放弃的 head 仍可查、可 diff；DB 快照 + 每版 `draft.md` 文件都保留；审批历史与审计链只追加。

## 5. 不做什么

- ❌ RAG / 向量库 / embedding / rerank / 检索选文（S2 只用调用方给的参考材料）；
- ❌ 自动定稿、自动批准、模型自批；
- ❌ `draft.docx`（v0 只交 Markdown）；
- ❌ OA / SSO / Keycloak / 公文系统对接；
- ❌ 把审校（proofread）作为独立场景；审校基线高风险召回 0.526，最多作为 S2 的**提级人审触发器**，不能作为上线能力；
- ❌ 扩展到通知/请示/报告之外的文种；不铺 17 个场景；
- ❌ 让模型生成联系方式、编造文号/条款/数字；
- ❌ 真实政务数据、外网调用、`danger-full-access`；
- ❌ 用 judge 分数或降低阈值来"通过"验收。

## 6. 验收指标与口径来源

**口径以 `workspace/eval-v1/scoring.md` §2 `doc_draft` 为准，不新增主观分。**

| 指标 | 口径 | eval-v1 基线（test 100） | 本任务出口 |
|---|---|---|---|
| 格式合格率 | 标题、主送、日期、署名四要素齐全占比（`det_draft`） | **0.963**（未达 100%） | e2e 对 `final` 复算必须 100%；装配稿 100% 由结构保证，**不宣称模型自主格式能力 100%**；模型原文的格式另记 |
| 要素覆盖（代理） | eval-v1 `det_draft` 的 key_point 覆盖 | **0.722**（未达 0.95） | e2e 只报单样本复算；人工审核兜底；不声称达标 |
| 政策引用准确率 | 材料中政策条款被正确引用（无编造）占比 | 口径见 scoring.md（分场景目标 ≥0.95） | 有参考材料时逐条核验；e2e 单样本报告，不声称达标 |
| 人工总分（judge） | judge/人工 `overall` 均值 | judge **4.963**（同源偏宽容，存疑） | **不作为验收依据**；需 50 条人工校准后才可用 |

复算方式：`scenarios/validators.py` 只读导入 `eval-v1/scripts/score.py` 的 `det_draft`，不复制规则、不改阈值。e2e 的样本数很小，所有实测数字标注"单样本、合成数据、非基线"。

### 6.1 C5 实测回填（单样本、合成数据、非基线）

C5 e2e 真引擎 `runs/e2e/c5-real-003`（`engine=moe-a3b`，5/5 断言，exit 0）；mock `runs/e2e/c5-mock-002`（`engine=mock`，5/5）。

| 指标/行为 | C5 真引擎 | C5 mock | 口径 |
|---|---|---|---|
| `det_draft.format_ok` | **1** | 1 | 装配稿；模型原文（body）单独为 `format_invalid` |
| `det_draft.key_point_hit` | **1.0** | 1.0 | 单样本，不是 100 条基线 |
| `forbidden_hits` | **0** | 0 | 无编造 |
| 未装配 raw | `validation.ok=false`（`format_invalid` / `missing_contact_block` / `missing_element`） | 同 | 审核人驳回 `要素缺失` |
| 修订后 | r2 装配通过；approve r2；final r2 | r2 | `summary.json` 断言 1/4 |

证据：[c5-real-003/summary.json](../../runs/e2e/c5-real-003/summary.json)、[c5-mock-002/summary.json](../../runs/e2e/c5-mock-002/summary.json)；同目录的 `requests.jsonl` / `events.ndjson` / `audit.ndjson` / `trajectory.ndjson` / `final/`。**单样本、合成数据、非基线；不据此声称公文能力达标。**

## 7. 已知风险

1. **审校是最大短板**：`summary_onepager.md` §3.1 高风险召回 **0.526**、整体召回 0.597（阈值 0.95/0.85）——审校不能作为上线场景；本 PRD 只在 S2 把它作为"提级人审"的参考信号，不改变验收。
2. **judge 同源偏宽容**：§3.2 judge 给 doc_draft **4.963/5**，与确定性要素覆盖 **0.722** 矛盾；因此本任务**不用 judge 分验收**，验收看确定性指标 + 人工。
3. **格式基线未满**：格式合格率 **0.963**，说明模型直出仍有 3.7% 不合格；v0 用模板装配保证成稿格式，但装配不能替代内容审核。
4. **要素表质量决定上限**：要素表本身错误（事由、时限、联系人）会被装配进正文；审核人必须核对要素表。
5. **数据与标注限制**：§3.4 kappa 为机器双路（最低 0.696），不等于人工标注质量；§3.6 真实法规仅 1 部，参考材料为合成/节选；本任务全部合成，不外推为真实政务效果。
6. **单样本**：e2e 为流程证据，不是质量基线；不据此声称"公文能力达标"。

## 8. 与其它场景/文档的关系

- 状态机、角色矩阵、双审计链：见 [../README.md](../README.md) 与 `review/README.md`（C2 落地）；
- 评测总口径：`C:/Users/ASUS/Desktop/workspace/eval-v1/scoring.md`（只读引用；实际路径以 `GOV_EVAL_V1_DIR` 为准）；
- 方向依据：`workspace/tasks/experiment-log.md` E131（2–3 场景收敛、评测先行、数据边界）。
