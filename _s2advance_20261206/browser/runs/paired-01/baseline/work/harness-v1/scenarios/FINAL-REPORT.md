# 业务闭环 C1–C6 最终验收报告

| 项 | 值 |
|---|---|
| 任务 | 业务闭环 2–3 场景（PRD + 人审/回退 + 最小 UI + 端到端证据） |
| 范围 | **C1–C6 六卡**；S1/S2/S3；人审/回退；最小 UI；真引擎 e2e |
| 日期 | 2026-11-27 |
| 结论 | **六卡全部落地；全量 `pytest` 673 passed；C5 真引擎/mock 均 5/5 断言、exit 0；C1–C6 范围内通过。** S3 决议召回 0.667 < 0.85 作为明确质量差距保留，未下调阈值；本文不把闭环通过冒充生产就绪。 |

> 数据全部合成；不使用真实政务数据；不引入 RAG/向量/embedding/rerank；不自动定稿；不改 `src/gov_harness/**`；不碰 `policy/policy.yaml`；不做 17 场景；不接 OA/SSO；不扩 C1–C6 之外的生产维度（OIDC/Postgres/等保等不在本任务范围）。

---

## 1. 交付物总表

| 卡 | 交付物 | 位置 |
|---|---|---|
| **C1** | 场景总览 + 3 份 PRD + 3 套 JSON Schema + 契约校验 + 5 模板 + 4 prompt + 3 组样例 | [README.md](README.md)、[S2 PRD](S2-doc-draft/PRD.md)、[S3 PRD](S3-minutes/PRD.md)、[S1 PRD](S1-policy-qa/PRD.md)、[contracts/](contracts/)、[contracts.py](contracts.py)、[templates/](templates/)、[prompts/](prompts/)、[e2e/fixtures/](e2e/fixtures/) |
| **C2** | 人审/回退领域：状态机、SQLAlchemy 存储、独立审计链、服务层 | [../review/](../review/) |
| **C3** | 14 条 `/v1/scenarios/**` API + 27 条 openapi + 契约测试 + 场景编排最小服务 | [../api/scenarios.py](../api/scenarios.py)、[../api/openapi.json](../api/openapi.json)、[service.py](service.py)、[artifacts.py](artifacts.py)、[generator.py](generator.py)、[policy.scenarios.yaml](policy.scenarios.yaml) |
| **C4** | 最小 UI（列表/详情/审批/回退/审计/SSE）+ 3082 服务 | [../web/](../web/)、[../scripts/web_server.py](../scripts/web_server.py)、[../scripts/run_web.ps1](../scripts/run_web.ps1) |
| **C5** | 真引擎/MockEngine + eval-v1 校验 + 三场景 e2e + evidence | [validators.py](validators.py)、[engine.py](engine.py)、[prompting.py](prompting.py)、[real_generator.py](real_generator.py)、[e2e/run_e2e.py](e2e/run_e2e.py)、[e2e/boundary.py](e2e/boundary.py) |
| **C6** | 全量回归 + PRD 实测回填 + 本报告 | 本文件；三份 PRD §6.1；[README.md §8](README.md) |

测试：[../tests/test_review_flow.py](../tests/test_review_flow.py)（C2 23）、[../tests/test_api_scenarios.py](../tests/test_api_scenarios.py)（C3 12）、[../tests/test_web_contract.py](../tests/test_web_contract.py)（C4 5）、[../tests/test_scenario_pipeline.py](../tests/test_scenario_pipeline.py)（C5 5）。

---

## 2. 逐卡验收

### C1：PRD + 契约 + 模板 + prompt + 样例

- 3 份 PRD 七节齐全；每份有输入/输出/失败语义、人审检查单、固定原因码、回退语义、不做什么、指标口径、风险。
- 契约：`contracts/S{1,2,3}.schema.json`，顶层 `{input, output}`、`additionalProperties=false`；`contracts.py` 提供 `validate_input/output` 与自检。
- 模板/prompt/样例：S2 三种文种模板、S3 纪要模板、S1 答案模板；4 个 v0 prompt；3 组合成 `input/gold/mock/sample_output`。

**实际输出**：

```text
[contracts] 3 fixture(s) / 6 check(s) / 0 failure(s)
exit=0
```

C1 的 Markdown 链接检查 15 links / 0 broken；用户已确认“通过 C1，进入 C2”。

### C2：人审 / 回退

- `review/state.py`：`draft → pending_review → approved → final`；`rejected → revise`；`expired → resubmit`；`final → revise` 新周期；固定原因码。
- `review/store.py`：SQLAlchemy 2.0（SQLite/WAL、NullPool）；`review_tasks / revisions / reviews`；CAS 更新。
- `review/audit.py`：独立 `review_audit.jsonl` 哈希链（复用 `audit_hash`）；与 gov 链分别验链。
- `review/service.py`：提交/批准/驳回/修订/回退/定稿/超时/CAS/幂等/自审拒绝/角色分离。

**实际输出**：

```text
tests/test_review_flow.py: 23 passed
full suite at C2: 651 passed
```

### C3：场景 API + openapi

- 新增 14 条 path：创建/列表/详情/单版/diff/submit/revise/restore/finalize/events/reviews/decide/audit/meta/samples（含 GET+POST 组合共 14 条 path）。
- openapi 总 **27** 条 = 旧 **13**（含 `/v1/usage`）+ 场景 14；旧 13 条 operationId 逐条锁定，旧语义不变。
- 创建幂等（`scope=scenario_tasks`）；403 自审/非审核角色；409 不同审核人/未批准先定稿/S1 引用门禁；422 契约；写产物走 `scenario.write_artifact`（1 行 tool_calls + 1 条 `kind=tool_call`）。
- 场景服务懒初始化：只有请求 `/v1/scenarios/**` 才建 review.db，既有用例不受影响。

**实际输出**：

```text
tests/test_api_scenarios.py: 12 passed
full suite at C3: 663 passed
```

### C4：最小 UI

- 静态页 + `fetch` + `fetch` 流式 SSE；任务列表、待审队列、S2/S3/S1 表单、正文/校验/引用/diff/轨迹/双审计/事件页签；驳回 dialog；回退/修订/定稿/批准。
- 无任意工具执行入口；无外网 CDN；无 `danger-full-access`；端口 3082。
- 三步手点（browser lane 实际点击）：clerk 创建未装配 S2 并提交 → reviewer 驳回 `要素缺失` → clerk 重生成 r2 → 提交 → reviewer 批准 → clerk 定稿。

**实际输出**：

```text
tests/test_web_contract.py: 5 passed
full suite at C4: 668 passed

review_audit kinds:
  revision.created / review.submitted / review.decided(reject, 要素缺失)
  revision.created / review.submitted / review.decided(approve) / task.finalized
audit kinds: decision.made x3, tool.executed x3
final: r2, artifacts/task-0001/r0002/final.md
```

截图：[c4-audit-tab.png](../runs/web-v1/c4-audit-tab.png)。

### C5：真引擎 / mock e2e

- `validators.py` 只读加载 `eval-v1/scripts/score.py`（`sys.dont_write_bytecode=True`），复用 `det_policy/det_draft/det_minutes`；另实现 S1 引用逐字、S2 装配/格式/联系方式、S3 一致性。
- `engine.py`：OpenAI-compatible（6017 / `moe-a3b`）+ `MockEngine`；每次调用写 `requests.jsonl`（prompt/response/usage/latency/mock）。
- `real_generator.py`：prompt → 引擎 → 解析/装配 → eval-v1 校验 → `GenerationResult`。
- `e2e/run_e2e.py`：S2 未装配→驳回→装配→批准→定稿；S3 纪要→批准→定稿；S1 引用门禁→批准→定稿；S2 restore 演示；5 断言；evidence。

**实际输出**：

```text
# 真引擎
c5-real-003: engine=moe-a3b, mock=false, result=pass, 5/5, exit 0, 8.81s, requests=5
# mock
c5-mock-002: engine=mock, mock=true, result=pass, 5/5, exit 0, 2.62s, requests=5

tests/test_scenario_pipeline.py: 5 passed
full suite at C5: 673 passed
```

**5 条断言**：

| # | 断言 | 真引擎实际 |
|---|---|---|
| 1 | final 只在 approved 之后；rejected 无 final | S2 rejected 时 `final_revision=null`；S1 r1 / S2 r2 / S2-restore r3 / S3 r1 的 approve revision == final |
| 2 | 每条 review 决定有审计 + `review.decide` 轨迹 | `review.decided=5`；`review.decide trajectory=5`；4 个 task 全覆盖 |
| 3 | restore 有 parent + `revision.restored` | r3 `parent_revision=1`、`restored_from=2`；审计 1 条 |
| 4 | 一次写 = 1 条 tool_calls + 1 条 `kind=tool_call` | S1 2/2、S2 3/3、S2-restore 4/4、S3 2/2 |
| 5 | S1 引用逐字 | 1 条 citation，`article_found/quote_found=true`，重算 ok |

### C6：全量回归 + 实测回填 + 本报告

**实际输出**：

```text
$ python -m pytest tests -q
673 passed in 48.49s
exit=0

$ python -m scenarios.contracts --check
[contracts] 3 fixture(s) / 6 check(s) / 0 failure(s)
exit=0

$ node --check web/app.js
exit=0

# 真引擎 UI 服务冒烟（build_app(engine_kind="real") + TestClient）
meta engine: {'kind': 'engine', 'model': 'moe-a3b', 'mock': False, ...}
create S2: 201, validation.ok=True, model=moe-a3b, mock=False, draft_chars=355
detail: 200, draft, S2
```

PRD 回填：三份 PRD 新增 **§6.1 C5 实测回填**（S2/S3/S1 真引擎 vs mock 的数字、证据链接、单样本声明）；见 [S2 PRD §6.1](S2-doc-draft/PRD.md)、[S3 PRD §6.1](S3-minutes/PRD.md)、[S1 PRD §6.1](S1-policy-qa/PRD.md)。

---

## 3. C5 实测（真引擎 vs mock）

| 场景 | 指标 | 真引擎 `moe-a3b` | mock | 说明 |
|---|---|---|---|---|
| S2 | `det_draft.format_ok` | **1** | 1 | 装配稿；模型原文 body 单独 `format_invalid` |
| S2 | `det_draft.key_point_hit` | **1.0** | 1.0 | 单样本 |
| S2 | `forbidden_hits` | **0** | 0 | 无编造 |
| S3 | `det_minutes.owner_recall` | **1.0** | 1.0 | 责任人逐字；一致性另硬拦 |
| S3 | `det_minutes.deadline_recall` | **1.0** | 1.0 | |
| S3 | `det_minutes.decisions_recall` | **0.667** | 1.0 | **低于 0.85；未下调阈值**；决议仍需人工确认 |
| S1 | `det_policy.citation_accuracy` | **1.0** | 1.0 | 真引擎 1 条 citation，mock 2 条 |
| S1 | `det_policy.faithful` | **1** | 1 | `forbidden_hits=0` |
| S1 | `det_policy.key_point_hit` | **1.0** | 1.0 | |
| S1 | `citation_check` | **1/1** | 2/2 | `approve` 门禁通过 |

> 所有数字均为**单样本、合成数据、非基线**；不能外推为“公文/纪要/政策问答能力达标”。S3 的 0.667 与基线 0.782 都低于 0.85，本任务没有降低阈值。

**evidence**：

- [c5-real-003/summary.json](../runs/e2e/c5-real-003/summary.json)（真引擎；`requests.jsonl` 5 条、`events.ndjson` 47、`audit.ndjson` 43、`trajectory.ndjson` 32、`final/` 4 个）
- [c5-mock-002/summary.json](../runs/e2e/c5-mock-002/summary.json)（mock；同结构）
- `review_chain_ok=true`；双链分别验哈希；`summary.boundary` 含 8 目录哈希（生成时 `tasks=be6c8721…`；E174 追加后见 §4）。

---

## 4. 边界哈希（7 个目录与 C1–C4 基线逐位相同；tasks 因 E174 日志追加变化）

```text
src             files=14  digest=sha256:7358865b43925973ca51f6f17a55f3e267bbb1dd273ade5931d6ca8b8dda8903
policy          files=6   digest=sha256:af27099fc0f90678e0584549fd845298a9419e1daa2b9aae281beee1a47a4642
controlplane    files=7   digest=sha256:dfe9901beab140b90d94da094e8a8da49b9c653ec56a6e9a5c3266fb6b207235
pacer           files=37  digest=sha256:85c77a5200fba658f66140dd64a8f28d3cf9bce2b5bae9065348bbb8b438d08c
entry           files=29  digest=sha256:fbb588089ee196b3b3a0ea8a572386dd305342fe8df3266aa45a8d8e585cda30
tasks           files=130 digest=sha256:4f443166f3ed0e7db4b8e1ea03d5a43beeb91a7c21dfb1a49e664af3b1a21b7d
eval-v1         files=140 digest=sha256:0cb999a57b29887625856b6626fbc7c7aebaaac2cdae06e7854846cf6453d1b4
compliance-v1   files=21  digest=sha256:9be28acfc429005b980e433113af3d2c74f24dd4165baafbfe89632add39c850
```

- **未改** `src/gov_harness/**`、`policy/policy.yaml`、`controlplane/`、`pacer/`、`entry/`、`workspace/eval-v1/`、`compliance-v1/`；`workspace/tasks/` 仅追加 E174（按用户 2026-11-27 要求），任务书/其他文件未改；
- **tasks 变化说明**：C5 evidence 生成时 `tasks=be6c8721…`；追加 E174 后当前 `tasks=4f443166…`；其余 7 目录未变。`c5-real-003`/`c5-mock-002` 是追加前的证据，代码边界以 7 目录为准。
- `eval-v1` 只读加载 `score.py`，`sys.dont_write_bytecode=True`，不写 `__pycache__`；
- 改动/新增集中在 `harness-v1/`：`review/`、`api/`、`scenarios/`、`web/`、`scripts/`、`tests/`、`runs/`（evidence）；
- `api/openapi.json` 27 条（旧 13 + 场景 14）；`policy.scenarios.yaml` 是新增场景策略，不是冻结 `policy/policy.yaml`。

---

## 5. 明确未做 / 质量差距

1. **S3 决议召回 0.667 < 0.85**（基线 0.782 也低于 0.85）：闭环通过、5 断言通过，但决议抽取质量未达标；**没有下调阈值**，决议仍需人工逐条确认。这是本任务最大的质量差距。
2. **真实 S1 门禁失败路径未出现**：真引擎首轮引用逐字（`s1_attempts=1`），没有真实触发“409 → 驳回 → 重生成”；该路径由 C3 的 `BadCitationGenerator` 测试覆盖，不是真实失败样本。
3. **UI 默认仍是 fixture**：3082 默认 `FixtureGenerator`（有 mock 横幅）；`-Engine real` 已做元数据/S2 创建冒烟（`moe-a3b`、`validation.ok=true`），但**没有在 UI 上完整手点一遍真引擎三步**。C4 的三步手点是 fixture。
4. **SSE `follow=1` 长连接未自动化**：C3 测 `follow=0` 快照；C4 的事件页签实现了 `fetch` 流，但不在自动测试里；evidence 的 `events.ndjson` 是流程后快照。
5. **没有 LLM judge**：只用 eval-v1 确定性指标；judge 4.963 同源偏宽容，未作为验收依据。
6. **不做 C1–C6 之外的生产维度**：静态 dev key（无 OIDC/SSO）、单 worker、SQLite（无 Postgres/多 worker）、无等保/备案/HA；这些不在本任务范围，也**不应把本交付称为生产就绪**。
7. **不做**：RAG/向量/embedding/rerank/检索选文、真实政务数据、外网调用、`danger-full-access`、自动定稿/自动批准、OA/SSO、`draft.docx`、ASR/说话人分离、17 场景。
8. **人审审计是独立链**：`src` 的 `AuditKind` 是闭集，`review.*` 不能追加进既有链；`evidence` 合并两条链、分别验链。这是 C1/C2 已确认的偏差。
9. **`prompting.py` 而非 `prompts.py`**：C1 的 `scenarios/prompts/` 是模板目录，同名模块冲突；C5 计划里的文件名未按原样使用。
10. **调试现场保留**：`runs/e2e/c5-real-001`（S3 字符串 topics 失败）、`c5-real-002`（旧 boundary 排序）是调试现场；最终以 `c5-real-003`/`c5-mock-002` 为准。
11. **eval-v1 路径**：`GOV_EVAL_V1_DIR` 可覆盖；默认绝对路径，跨机器需同步该目录。

---

## 6. 最可能被打回的三点

1. **把“闭环通过”当“三场景质量达标”**：S3 决议召回 0.667 < 0.85；S1 首轮引用通过不等于真实法规/拒答达标（基线引用 0.940、拒答 0.750）；S2 单样本 key_point 1.0 不等于基线 0.722 的整体能力。C5 只承诺链路/人审/审计/引用可验，不承诺 eval 阈值。若验收要求“指标也过”，本交付会被打回——正确口径是“闭环 + 明确质量差距”。
2. **真实失败/真实 UI 证据不足**：真实 S1 没有失败样本；真引擎 UI 只做了元数据 + S2 创建冒烟，没有在 3082 上完整手点真引擎三步；C4 的三步是 fixture。若要求“真实人在 UI 上跑真引擎全流程”，还差一次手点 + 一次真实引用失败/重生成。
3. **生产就绪被误读**：静态 dev key、单 worker、SQLite、独立审计链、无 SSO/Postgres/等保；这是 C1–C6 范围内的“可运行闭环”，不是生产系统。若按生产标准验收（身份、并发、合规、高可用），会被打回；这些维度不在本任务范围，报告必须明说。

---

## 7. 结论

- **C1–C6 六卡全部落地并有可复跑证据**：`pytest` 673 passed；C5 真引擎/mock 5/5；8 目录边界与基线逐位相同；PRD 实测已回填。
- **闭环成立**：起草 → 提交 → 人审（批准/驳回）→ 修订/回退 → 定稿；每步有状态机、CAS、幂等、审计、轨迹、产物；S1/S2/S3 三场景都跑通。
- **不冒充**：S3 0.667 的质量差距、真实 S1 失败路径缺失、UI 默认 fixture、生产维度未做，全部在本文“未做/质量差距”和“最可能被打回”中列明。
- **范围**：C1–C6；S1/S2/S3；合成数据；不扩 17 场景、不引 RAG、不接 OA/SSO、不做自动定稿。
