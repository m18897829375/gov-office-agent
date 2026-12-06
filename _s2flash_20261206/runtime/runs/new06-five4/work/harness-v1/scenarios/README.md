# scenarios — 业务闭环 2–3 场景

> 本目录把"文档产出 → 人审 → 定稿"落成可执行的三场景闭环：**S2 公文初稿、S3 会议纪要、S1 政策法规问答（无 RAG 版）**。
> **评测**由 `s3-eval` 的真实评测集承担；`scenarios/validators.py` 只做输入/结构校验（不产出分数）。**eval-v1 已于 2026-11-30 删除**，本目录不再依赖它；数据全部合成，不使用真实政务数据。
> **C1–C6 已落地：C1 文档/契约/模板/prompt/样例；C2 人审/回退；C3 API；C4 UI；C5 真引擎/mock e2e；C6 实测回填 + 最终报告（见 [FINAL-REPORT.md](FINAL-REPORT.md)）。**

## 1. 三场景总览

| 编号 | 场景 | 映射 eval-v1 | 输入 | 输出 | 优先级 | 基线（test 100） |
|---|---|---|---|---|---|---|
| **S2** | 公文初稿 | `doc_draft` | 文种 + 要素表 + 参考材料 ≤3 | `draft.md`、要素覆盖表、格式校验 | 第一 | 格式 **0.963**、要素覆盖 **0.722**、judge 4.963（存疑，不用） |
| **S3** | 会议纪要 | `minutes` | 会议元信息 + 参会名单 + 记录文本 ≤8K 字 | `minutes.md`、决议表、待办表、一致性校验 | 次优先 | 责任人 **1.000**、期限 **0.972**、决议召回 **0.782（未达标）** |
| **S1** | 政策法规问答 | `policy_qa` | 问题 + **显式文档集** ≤5 篇（不做检索） | `answer.md`、引用数组、逐条核验、拒答 | 最后 | 引用 **0.940**、忠实度 **1.000**、拒答 **0.750（未达标）** |

不变的红线：**不做 RAG/向量/embedding/rerank/检索选文**；**不做自动定稿**；**审校不作为独立上线场景**（高风险召回 0.526，最多作 S2 提级人审触发器）；**不铺 17 个场景**。

## 2. 状态机（三场景共用，落库 + 落审计）

```text
draft ──submit──▶ pending_review ──approve──▶ approved ──finalize──▶ final
                       │  │
                       │  └──timeout(SLA, 默认 24h)──▶ expired ──resubmit──▶ pending_review
                       └──reject(reason_code)──▶ rejected ──revise──▶ draft(revision+1)

编辑/回退扩展（v0 明确允许）：
  draft ──revise──▶ draft(revision+1)
  draft / rejected ──restore──▶ draft(revision+1)   # 回退到更早 revision
  final ──revise──▶ draft(revision+1)               # 新周期；旧 final 快照只读
  final ──finalize──▶ final                          # 幂等，返回同一 final
```

| 当前 | 动作 | 新状态 | 关键约束 |
|---|---|---|---|
| `draft` | submit | `pending_review` | 仅创建人；记 `submitter_id`、`due_at` |
| `draft` | revise | `draft`（rev+1） | 编辑/重生成 |
| `draft` | restore | `draft`（rev+1） | 目标 revision < head |
| `pending_review` | approve | `approved` | 审核人 ≠ 提交人；记 `reviewer_id/role/decided_at` |
| `pending_review` | reject | `rejected` | `reason_code` 必填（固定枚举） |
| `pending_review` | timeout | `expired` | `now > due_at` |
| `rejected` | revise | `draft`（rev+1） | `parent_revision=被驳回版` |
| `rejected` | restore | `draft`（rev+1） | 回退 |
| `expired` | resubmit | `pending_review` | 同一 revision；新 `due_at` |
| `approved` | finalize | `final` | 写 `final.md`；任务置 completed |
| `final` | finalize | `final` | 幂等，不产生第二份 |
| `final` | revise | `draft`（rev+1） | 新周期；旧 final 只读 |
| 其他 | — | 拒绝 | 409 `state_conflict` + 审计 `review.invalid_transition` |

**SLA**：默认 24h，可在创建任务时覆盖；超时由服务在读取/决定时扫描并落 `review.expired`，之后可 `resubmit`。

**驳回原因枚举（固定）**：`要素缺失` / `格式不合规` / `事实错误` / `引用不实` / `口径不符` / `其他`（"其他"必须给文本）。原因码是唯一结构化判据，自由文本只作补充。

## 3. 角色矩阵

| 动作 | 起草人 `clerk` | 审核人 `reviewer` | 管理员 `admin` |
|---|---|---|---|
| 新建 / 提交 / 修订 / 回退 / 定稿（自己的任务） | ✓ | ✓ | ✓ |
| 查看任务正文 | 自己的 | 同租户全部 | 同租户全部 |
| 审批队列 / 批准 / 驳回 | ✗ 403 | ✓ | ✓ |
| 自审（`submitter_id == reviewer_id`） | — | **一律拒绝** | **一律拒绝** |

硬规则：提交人 ≠ 审核人按 **user_id** 判定，不按角色；审批单必须记 `reviewer_id / role / decided_at / reason_code / reason_text`。

## 4. 关键边界与已知偏差（先读）

1. **不改 `src/gov_harness/**`**：`AuditKind` 是闭集，`review.*` 不能追加进既有审计链。因此 `review/` 维护一条**独立的人审审计链**（复用 `audit_hash` 算法与同样格式），`evidence/audit.ndjson` 是合并视图，两条链**分别**验链。这是"单链 vs 双链"的已知偏差，需在 C1 验收时确认。
2. **场景任务就是真实 API 任务**：创建时同时写 `rt.store` 与 `api_tasks` 元数据，`/v1/tasks/{id}`、`/trajectory`、`/audit/export` 原样可用；场景专用端点只做生命周期/人审/事件。
3. **写文档必须过七步网关**：`draft.md`/`final.md` 由新工具 `scenario.write_artifact` 写入（`write` + 幂等 + 读回 verify），每次写 = 1 行 `tool_calls` + 1 条 `kind="tool_call"` 轨迹。
4. **校验工具内置、评分外置**：`scenarios/validators.py` 是 harness 自身的输入/结构校验（`norm` / `coverage` / `deadline_hit` / `format_detail` + 三场景门禁），**不产出评测分数**；评测由 `s3-eval` 的真实评测集承担，两边不可比。eval-v1 已于 2026-11-30 删除。
5. **S2 v0 分工**：模型只写正文/全稿，**主送、落款、成文日期、标准联系方式块由装配器从要素表生成**；模型 prompt 明确禁止生成联系方式。`assemble=false` 的未装配稿会被检查单拦下（e2e 用它确定性地演示"审核拦截"，不是伪造模型缺陷）。
6. **S3 决议是辅助**：决议召回基线 0.782（目标 0.85，未达标），必须由审核人逐条人工确认；系统不把模型决议当权威结论、不自动分发。
7. **S1 引用门禁**：`approve` 前重算逐字核验，任一条不通过 → 409，审核人只能驳回 `引用不实`；拒答合理性由人工确认。
8. **final 只读**：`final` 内容不可编辑；要改只能 `revise` 新 revision 起新周期，旧 final 快照保留。
9. **不做**：RAG/检索、OA/SSO、`draft.docx`、ASR/说话人分离、自动定稿、真实政务数据、外网调用、`danger-full-access`、多 Agent、17 场景。

### 4.1 DSH 任务书：B2B 去步骤脚本、模型自主选工具、服务端前置

`scenarios/dsh_generator.py` 生成的 DSH 任务书（prompt）在 B2B 之后**不含编号步骤脚本**：

- **删掉的东西**：`_INITIAL_STEPS` / `_REVISE_STEPS`（"第 1 步调 X、第 2 步调 Y"）、
  "禁止调用 6 个之外的任何工具"、"必须按顺序"、以及写死在 prompt 里的工具参数模板。
  证据：B2A e2e 里任务书写死了顺序，模型 32 次工具调用 **0 次** `skill`——技能只是背景。
- **保留的东西**：场景产出要求（`scenarios/prompts/*`，含输入要素/材料）、`_dsh` 令牌、
  `task_id`/`revision`/`stage`/`assemble`、驳回原因与上一版正文、业务契约
  （AI 只起草 / 人审 / 不得 finalize / 不得编造；S1 逐字引用或拒答；S2 只写正文；
  S3 决议人工确认、责任人在名单、期限可解析）。
- **只给意图级指令**：先用 `skill` 加载本场景岗位技能（一次）→ 用 `biz_read_context`
  读 `contract` / `allowed_tools` → **工具顺序由模型自己决定** → 修订轮用
  `biz_revision_revise`（不新建初稿）→ 落稿后提交。可用工具以 `allowed_tools` 为准，
  不再在 prompt 里枚举"只能这 6 个"；也没有 shell/web（profile 本来就没开）。
- **状态前置在服务端**（`scenarios/business_tools.py`，API 与 MCP 共用）：
  `biz_draft_write` 只在 `draft`；`biz_revision_revise` 只在 `draft`/`rejected`；
  `biz_draft_submit` 需有 revision 且 `validation.ok=true`（S1 还要 `citation_check.ok=true`）；
  违反一律 **409**（不 500），message 直接指路该换哪个工具。`finalize` 工具不存在。
  这样"驳回→修订"的证据链不再依赖模型记性，也不是靠 prompt 写死。
- **判据**：一条需求如果能让程序判对错（状态、校验、引用、责任人/期限），就不该写进
  prompt；prompt 只留"技能回答不了、程序也判不了"的口径部分。
- **e2e 计量口径（与上面的自主选工具配套）**：写工具 1:1 只比对
  「`tool_calls` 行数 == 非 `dedup_hit` 的 `kind="tool_call"` 轨迹条数」；同 args 的
  幂等重放按网关口径复用 1 行 `tool_calls` + 1 条 `dedup_hit=true` 轨迹，单列在
  `detail.dedup_trajectory`，不算第二次业务写（`scenarios/e2e/run_e2e.py::_write_accounting`）。


### 4.2 B3：继续修改（instruction）与文本材料（口径）

工作台可以「继续改」AI 的稿子，但**没有**新增任何批准/定稿能力，也**没有**给模型新的工具。

- **一次指令 = 一次 revise**：`POST /v1/scenarios/tasks/{id}/messages` 的 `instruction`
  （1–4000 字）走 `ScenarioService.add_message()` → `revise(mode="regenerate", instruction=…)`。
  允许 `draft` / `rejected` / `final`（`final` 起新周期，旧 final 只读）；
  `pending_review` / `approved` **一律 409**（先由人审批准/驳回或超时），`expired` 只能 resubmit。
  即：起草人不能把正在被审的版本顶掉，也不能用"继续修改"代替批准。
  另：DSH 任务书要求"落稿后提交审批"，模型可能在**会话里就把这一版提交了**；此时
  `submit=true` 的意图已满足，`add_message()` 复用那张待审单（不重复提交、不给假 409）。
- **指令进 prompt（加性）**：`DSHGenerator.generate(instruction=…)` 把它逐字写进任务书
  `## 本轮指令（起草人要求继续修改的地方）` 块，并写明"不得覆盖业务契约、不得越权提交/批准/定稿"；
  同时写进该次会话 `meta.json.instruction`，与 `session_id` / `target_revision` 一起成为审核证据。
  `FixtureGenerator` / `RealGenerator` 没有这个形参，`ScenarioService._generate()` 按签名分派：
  它们仍走旧口径（指令拼进 `feedback` 的「补充要求」），**不会** TypeError、行为不变。
- **材料进 `references`（加性）**：`POST /v1/scenarios/tasks/{id}/materials` 收 `{name, text}`，
  v0 只收**纯文本**：`.txt/.md/.markdown/.text`、≤3 篇、每篇 ≤8000 字、无 NUL/非法编码、
  文件名不许带路径；**仅 `draft`**、仅创建人、仅 S2（S1 的 `documents` / S3 的 `transcript`
  口径不同，不做"任意文本硬塞"）。材料写进任务输入 `references`（`ReviewStore.update_task`；
  review 域没有公开的"更新输入"入口，B3 不改 `review/**`），因此**下一次 revise 的任务书**
  与确定性校验读到的都是同一份材料；`_enrich` 另给只读 `materials` 视图供 UI/审核人核对。
- **证据边界（如实披露）**：材料变更**不新开审计事件**——`review/audit.py` 的 `REVIEW_KINDS`
  是闭集、`AuditKind` 在 `src` 里也是闭集，B3 不改这两处；可核的是 ① 任务输入 `input_json`
  快照、② 该次会话 `meta.json.material_doc_ids`、③ 每次 revise 的 `revision.created` 审计。
- **不加的东西**：不新增 MCP 工具、不暴露文件系统/上传执行、不自动定稿、不自动批准、
  不改 `biz_read_context` 的返回形状（它仍不返回 `input`，避免诱导模型抄长 JSON）。


## 5. 目录导航

| 路径 | 内容 | 状态 |
|---|---|---|
| `S1-policy-qa/PRD.md` | S1 PRD（七节） | C1 |
| `S2-doc-draft/PRD.md` | S2 PRD（七节） | C1 |
| `S3-minutes/PRD.md` | S3 PRD（七节） | C1 |
| `contracts/S{1,2,3}.schema.json` | 输入/输出 JSON Schema | C1 |
| `contracts.py` | 契约加载/校验 + `python -m scenarios.contracts --check` | C1 |
| `templates/` | 三种公文模板 + 纪要模板 + S1 答案模板（v0） | C1 |
| `prompts/` | 每场景 v0 prompt（版本号在文件名） | C1 |
| `e2e/fixtures/` | 合成样例（input/gold/mock/sample_output） | C1 |
| `policy.scenarios.yaml` | 场景写工具策略（基础规则镜像 + 1 条 allow） | C3 |
| `validators.py` | 内置校验工具 + 三场景结构门禁（不产出分数） | C5 |
| `engine.py` | 真引擎 / MockEngine / `requests.jsonl` | C5 |
| `prompting.py` | prompt 渲染/feedback/previous/指纹（避免与 `prompts/` 同名） | C5 |
| `real_generator.py` | `RealGenerator`（引擎 + 内置结构校验） | C5 |
| `service.py` | 生成、修订、回退、定稿、S1 门禁；B3：`add_message`（指令 → 新 revision）、`add_material`（文本材料 → `references`） | C3/B3 |
| `dsh_generator.py` | `DSHGenerator`：开任务 → 意图级任务书（skill + allowed_tools，无步骤脚本）→ DSH 会话 → 回读 committed revision；B3：`instruction` / `materials` 加性入 prompt 与会话 meta | D3/B2B/B3 |
| `business_tools.py` | 3 个业务写工具过网关 + **写/提交的服务端状态前置**（409） | D2/B2B |
| `e2e/run_e2e.py` | 三场景端到端（**默认 DSH**；`--engine mock` 仅 CI；`--engine real` 需 `--dev-real`） | C5 |
| `runs/e2e/<run_id>/` | 每次运行产物（`summary.json` / `requests.jsonl` / `events.ndjson` / `audit.ndjson` / `trajectory.ndjson` / `final/`） | C5 生成 |

> C2 `review/`、C3 `api/scenarios.py`、C4 `web/`、C5 `scenarios/e2e/`；测试在 `tests/`（C2/C3/C4/C5），全量入口 `pytest tests -q`。

## 6. 契约与版本

- **契约**：`contracts/S*.schema.json` 顶层 `{input, output}`，`additionalProperties=false`；输出里的 `validation.issues[].code` 为固定枚举（见 schema）。
- **版本**：模板/ prompt 文件名带 `v0`；内容一旦用于真引擎运行，指纹（sha256）写入 `summary.json` 与任务元数据；改内容必须换版本号或记录新指纹。
- **自检**（C1 即可跑）：

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1
python -m scenarios.contracts --check
# 期望：3 fixture(s) / 6 check(s) / 0 failure(s)，exit 0
```

## 7. 运行入口（C2–C5 落地后；WP13-B1 起**默认 DSH**）

```powershell
# 三场景端到端（**默认** engine=dsh：真实 DSH headless 会话 + 业务 MCP；
# 先确认 127.0.0.1:6017/health = 200，且 dsh\dsh-home\profiles\biz 存在）
python scenarios\e2e\run_e2e.py --engine dsh --out runs\e2e --run-id b1-single-01

# 直连模型对照（**dev-only**，不是产品路径；必须显式 --dev-real，否则 exit 2）
python scenarios\e2e\run_e2e.py --engine real --dev-real --out runs\e2e --run-id dev-real-01

# 无引擎（**仅 CI / 断网**；summary.engine=mock，不冒充真引擎）
python scenarios\e2e\run_e2e.py --engine mock --out runs\e2e --run-id ci-mock-01

# 最小 UI（端口 3082，避开 6017/3080/3081；**默认 engine=dsh**）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_web.ps1
# 夹具 UI（**仅演示/测试**：mock=true，不产生 DSH 会话）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_web.ps1 -Engine fixture
# 直连真引擎 UI（**dev-only 对照**；必须显式 -DevReal）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_web.ps1 -Engine real -DevReal
```

任务与会话绑定（WP13-B1，只读）：`GET /v1/scenarios/tasks/{id}` 的详情带 `sessions` 摘要、
`dsh_session_id` / `session_stage` / `session_profile` / `generation_status`；
`GET /v1/scenarios/tasks/{id}/sessions` 返回该任务的 DSH 会话证据列表（按 `business_task_id` 过滤，
无会话返回 `{"items": [], "total": 0}`，`include_in_schema=False` 不破 openapi path 计数）。

evidence 结构（C5 生成，`runs/e2e/<run_id>/`）：`summary.json`（C5 口径 5 条断言 / DSH 口径 6 条断言
（多一条 `task_session_binding`）+ 场景/task_id/revision/耗时 + 8 目录边界）、`requests.jsonl`、
`events.ndjson`、`trajectory.ndjson`、`audit.ndjson`（双链合并 + 分别验链）、`final/`（各版 draft 与 final）。

## 8. C5 实测 + C6 最终验收

- **全量回归**：`pytest tests -q` → **673 passed**（628 基线 + C2 23 + C3 12 + C4 5 + C5 5）。
- **C5 真引擎**：[c5-real-003/summary.json](../runs/e2e/c5-real-003/summary.json)（`moe-a3b`，5/5 断言，exit 0，8.81s）；**mock**：[c5-mock-002/summary.json](../runs/e2e/c5-mock-002/summary.json)（`mock`，5/5，2.62s）。
- **实测**：S2 `format_ok=1`/`key_point_hit=1.0`；S3 `owner=1.0`/`deadline=1.0`/`decisions=0.667`（**低于 0.85，未下调**）；S1 `citation=1.0`/`faithful=1`/`key_point=1.0`。全部为**单样本、合成数据、非基线**。
- **边界**：7 个代码/外部目录与 C1–C4 基线逐位相同（`src 7358865b…`）；`workspace/tasks/` 因用户要求追加 E174 日志而变化（C5 evidence 时为 `be6c8721…`，当前为 `4f443166…`）；详见 [FINAL-REPORT.md](FINAL-REPORT.md)。
- **最终报告**：[FINAL-REPORT.md](FINAL-REPORT.md)（逐卡 C1–C6、实际输出、未做、最可能被打回的三点）。


## 9. 与既有文档/结论的关系

- 方向依据：`workspace/tasks/experiment-log.md` **E131**（2–3 场景收敛、评测先行、数据边界、90 天路线）；
- API 与人审两阶段：**E153/E154**（12 条 path 基线；本任务在其上新增场景端点，不改既有语义）；当前 `openapi.json` 实际为 **27** 条（旧 13 + 场景 14；含 `/v1/usage`）；
- 控制面七步/审计/轨迹：`harness-v1/04-架构与控制面设计.md` §2–§3；
- 评测：`s3-eval` 真实评测集（S1/S2/S3）；本目录只做结构门禁，不产出分数；
- 范围红线：`harness-v1/09-路线图与验收.md` R9（不把 RAG/业务闭环拉进 harness 主线）与本任务的分工对照；
- 研究结论：`harness-v1/09-路线图与验收.md` §4（七项对比实验）与 `experiment-log.md` E131/E135/E141/E153/E154/E172/E173。

> 历史文档口径：`S1-policy-qa/PRD.md`、`S2-doc-draft/PRD.md`、`S3-minutes/PRD.md`、`FINAL-REPORT.md` 里出现的 `eval-v1` / `det_*` 表述是 2026-11-27 当时的实现与基线记录，**按历史原样保留**；现行实现见 `validators.py` 的 docstring。
