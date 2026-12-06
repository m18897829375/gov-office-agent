# 业务 MCP 服务器（D2）

`mcp/business_server.py` 是**业务工具面**的 stdio MCP 服务器。它自己**不持有任何业务
状态**：每个工具调用都被翻译成对既有 HTTP API 的调用，真正的写发生在 API 进程内，
由 `ScenarioService` 交给网关走完 `validate → decide → claim → execute → verify →
commit`（外加 journal `begin`/`commit`）。因此 gov 审计链与人审审计链都只有**一个写入
者**，不会被 MCP 进程跨进程抢写。

```
DSH ──stdio MCP──▶ mcp/business_server.py ──HTTP──▶ api/app.py (:8000)
                                                     └─ ScenarioService ─▶ rt.gateway.invoke
                                                                            ├─ tool_calls（一调用一行）
                                                                            ├─ journal begin/commit
                                                                            ├─ trajectory kind=tool_call
                                                                            └─ artifacts/<task>/rNNNN/draft.md
```

## 启动

```powershell
$env:BIZ_API_BASE = "http://127.0.0.1:8000"   # 必填；缺失 → 启动立即失败（退出码 2）
python .\mcp\business_server.py
```

| 环境变量 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `BIZ_API_BASE` | **是** | 无 | 业务 API 基址。**故意不给默认值**，避免静默连到生产端口 |
| `BIZ_API_KEY` | 否 | `clerk-key` | `Authorization: Bearer <key>`；默认对应起草人（clerk）身份 |
| `BIZ_RUN_DIR` | 否 | `<repo>/runs/business-mcp` | 服务器自己的运行目录（只放 links） |
| `BIZ_LINKS_PATH` | 否 | `<BIZ_RUN_DIR>/mcp-links.ndjson` | 写调用的链接记录 |
| `BIZ_TASK_TIMEOUT_MS` | 否 | `30000` | 单次工具调用的墙钟预算；超时返回 `ok:false, code=timeout` |

> `mcp/` 目录**不能有 `__init__.py`**：顶层 `mcp` 是已安装的 MCP SDK 包名，加了
> `__init__.py` 会让 `import mcp` 解析到本地目录。当前目录下无 `__init__.py`，因此
> `harness-v1/mcp` 只是 PEP 420 的 namespace portion，SDK 的正规包仍然优先。

## 六个工具

| 工具 | 读写 | 幂等键 | 后端动作 | 失败语义 |
|---|---|---|---|---|
| `biz_read_context` | 只读 | — | `GET /v1/scenarios/tasks/{id}`；无 `task_id` 时读模板/样例/prompt/状态机 | 4xx 透传；不发写；成功返回都带 `contract` + `allowed_tools` |
| `biz_draft_write` | 写 | `{task_id}:{revision}` | 无 `task_id` 先 `POST /tasks/open`，再 `POST /tasks/{id}/drafts` | 4xx 透传，`ok:false`；**状态前置 409**（仅 `draft`） |
| `biz_draft_validate` | 只读 | — | 进程内确定性校验（`scenarios.validators`） | 校验失败 → `ok:true, validation.ok:false`；eval-v1 缺失 → `validator_unavailable` |
| `biz_draft_submit` | 写 | `{task_id}:{revision}:submit` | `POST /tasks/{id}/submit`（body `{"gateway": true}`） | 409（状态机 / 前置）/403（越权）透传 |
| `biz_revision_revise` | 写 | `{task_id}:{revision}` | `POST /tasks/{id}/drafts`（`source="revised"`） | 同上；**状态前置 409**（仅 `draft`/`rejected`） |
| `biz_task_status` | 只读 | — | `GET /v1/scenarios/tasks/{id}` | 404 透传；带 `allowed_tools` |

## 契约块与 `allowed_tools`（B2A/B2B）

`biz_read_context`（有 `task_id` 与无 `task_id` 两种成功返回）与 `biz_task_status`
都额外返回两块**只读**字段，既有字段一个不改：

- `contract`：业务铁律块，与 `AGENTS.md`、office persona、`docs/office-business-contract.md`
  同源（ADR 0001 §Decision 4）。键：`runtime` / `division` / `gateway` /
  `write_preconditions` / `no_fabrication` / `s1` / `s2` / `s3` / `no_finalize` / `sources`。
- `allowed_tools`：按**人审状态**派生的可用写工具，与
  `scenarios/business_tools.py` 的服务端前置同一口径：

  | state | `write`（模型侧提示） | 依据 |
  |---|---|---|
  | 无任务 / `draft` | `biz_draft_write`, `biz_draft_submit`, `biz_revision_revise` | 新建/改稿/提交 |
  | `rejected` | `biz_revision_revise`, `biz_draft_submit` | 修订轮**不允许**新建初稿 |
  | `expired` | `biz_draft_submit` | 内容不变，重新提交 |
  | `pending_review` / `approved` / `final` | （空） | 等人工裁决 / 定稿只读 |

  另有 `read_only`（3 个只读工具）与 `note`（一句话说明当前该做什么）。

`biz_read_context(task_id=…)` 返回的任务视图**去掉了 `input` 与 `head.content` /
`head.output`**（B2B）：任务输入与上一版正文已经写在 DSH 任务书里，重复返回会诱导模型
把整段输入再抄进工具参数——现场证据是 `b2b-e2e-01/02` 里模型内联整份 `input`，长 JSON
写坏后被 DSH 判 `MALFORMED_RESPONSE` 终止会话。其余字段（`state` / `current_revision` /
`head.validation` / `reviews` / `allowed_actions` …）原样保留。

**口径要点**：`allowed_tools` 是给模型的提示，真正拦人的是服务端（见下一节
"服务端状态前置"）。两者必须一致，测试 `test_read_context_task_carries_state_dependent_allowed_tools`
锁定这层一致性。

## 服务端状态前置（B2B：不靠提示词）
B2A 的 e2e 证据是"模型 32 次工具调用 0 次 `skill`"——当顺序与工具白名单写死在任务书里时，
技能只是背景。B2B 把任务书改成意图级后，"能不能写、该用哪个写工具"必须由服务端裁决，
否则换模型/换措辞就会破坏"驳回 → 修订"的证据链。实现在
`scenarios/business_tools.py`（写经网关前的预检，**API 与 MCP 两条路径共用**）：

| 动作 | 允许的状态 | 违反时 |
|---|---|---|
| `biz.draft.write`（新建初稿） | 仅 `draft` | `StateConflict` → **409**，message 指路"修订请用 `biz_revision_revise`"或"当前状态不可写" |
| `biz.revision.revise`（修订） | `draft` / `rejected` | 409（`pending_review`/`approved`/`final` 不可修订） |
| `biz.draft.submit`（提交） | 有 revision 且 `validation.ok=true`；S1 还要 `citation_check.ok=true` | 409，message 说明缺什么（不 500） |

前置拒绝**不进网关**：不产生 `tool_calls` 行、不产 journal、不落产物；MCP 侧仍按
"写调用一行 links"记一条 `http_status=409` 的链接（便于对账，不代表写成功）。
`finalize` 工具**不存在**（工具面只有 6 个业务工具，`biz_finalize` 直调返回 `unknown_tool`）。


## B3：指令与材料不进工具面（仍是 6 个工具）

工作台的「继续修改」与「附件（文本材料）」是 **API + 任务书**级能力，**不是**新工具：

- 指令（`instruction`）由 `POST /v1/scenarios/tasks/{id}/messages` 写进 DSH 任务书的
  `## 本轮指令` 块，并落到该次会话 `meta.json.instruction`；模型仍只能用原来的 6 个业务工具落稿，
  也仍然没有 `biz_finalize`/approve。
- 材料（`POST /tasks/{id}/materials`）写在**任务输入** `references` 里；工具照旧只传 `task_id`，
  由服务端自己读任务输入（`biz_draft_validate` 带 `task_id` 即读）。任务书另给一份材料清单
  （`doc_id` + 标题 + 字数），但**不把整份材料内联进工具参数**——B2B 的教训是长 JSON 抄进参数
  会被判 `MALFORMED_RESPONSE`。
- 所以 MCP 侧**不需要也不提供**任何"上传 / 读文件 / 执行"工具；`biz_read_context` 的返回形状也没变
  （仍不返回 `input` / `head.content`）。

参数一览（每个工具都接受可选 `_dsh`）：

```jsonc
// biz_read_context
{"task_id": "", "scenario": "S1|S2|S3", "include_samples": true, "_dsh": {...}}
// biz_draft_write（content 必填）
{"content": "...", "task_id": "", "scenario": "S2", "input": {...}, "title": "",
 "sla_hours": 24, "revision": 1, "source": "generated|revised|manual", "assemble": true}
//   ↑ scenario/input/title/sla_hours 只在「没有 task_id、要开新任务」时给；
//     任务已存在时只传 task_id（内联整份 input 会把 JSON 写坏 → DSH MALFORMED_RESPONSE）
// biz_draft_validate
{"scenario": "S1|S2|S3", "content": "...", "input": {...}, "output": {...},
 "assemble": true, "task_id": "", "request_id": "", "date_cn": "二〇二六年十一月二十七日"}
//   ↑ 给了 task_id 就由服务端读任务 input；content/output 也建议按 task_id 引用，
//     不要把整份输入抄进参数
// biz_draft_submit
{"task_id": "task-0001", "revision": 1}      // revision 缺省 → 先只读 GET 当前 head
// biz_revision_revise（content 必填）
{"task_id": "task-0001", "content": "...", "new_revision": 2, "assemble": true}
// biz_task_status
{"task_id": "task-0001"}
```

返回一律是**结构化 dict**：成功 `{"ok": true, ...}`；失败
`{"ok": false, "error": {"code", "message", "status"}}`，其中 `status` 是后端 HTTP 码
（连接失败为 `0` + `code="transport_error"`）。**4xx 一律 `ok:false`，绝不包装成成功。**

## `_dsh` 与 `join_kind`

MCP stdio 不把 DSH 的 `sessionId` / `callId` 传给服务器，所以工具参数里留了可选
`_dsh: {"session_id", "call_id"}`：

- 两者都非空 → `join_kind = "exact"`（可精确对齐 DSH 侧调用）；
- 缺省 / 只给一半 → `join_kind = "heuristic"`（**不会静默当 exact**）。

## links 记录（只有写工具写）

每次**写**工具调用追加一行（成功与失败都记，便于对账）：

```json
{"ts":"2026-11-27T04:34:55.201029+00:00","tool":"biz.draft.write",
 "idempotency_key":"task-0001:1",
 "args_digest":"sha256:e14f9aa7b66b9df0195d222488b5a4d69fb97a22b7c8b6c97c1869682f573270",
 "http_request_id":"req-4e312bc708a4","http_status":200,
 "dsh_session_id":"sess-abc","dsh_call_id":"call-xyz","join_kind":"exact"}
```

- `args_digest = sha256(canonical_json(clean_args))`，`clean_args` 去掉所有 `_` 前缀键
  （与 `controlplane/lab_gateway._clean` 同义，`sort_keys=True, separators=(",",":")`）；
- `http_request_id` 是本次请求的 `X-Request-Id`；
- **只读工具不写 links、不产 journal**（E172 口径：一调用一行只针对写调用）。

## 审批归属

- 业务写**不**在网关产生第二张审批单：网关 `InvokeContext.autonomy =
  AUTONOMOUS_WITH_AUDIT`，与 `scenario.write_artifact` 同口径；
- 人审由业务状态机承担：`draft → submit → pending_review → approve/reject`，
  审批人必须是 reviewer/admin 且不能是提交人；未批准就 `finalize` 会落
  `finalize.denied` 审计并返回 409 `state_conflict`。
- 因此"谁批的"要看**人审审计链**（`review_audit.jsonl` / `GET /v1/scenarios/audit`），
  而"谁写的、写了什么"看网关的 `tool_calls` + journal + `links.ndjson`。

## 与 E172（T42 控制面接入）的异同

| 维度 | E172（`controlplane/lab_gateway_server.py`） | D2（本服务器） |
|---|---|---|
| 工具来源 | lab 的 12 个工具 | 业务面的 6 个工具 |
| 写工具 | `write_result` / `start_batch` / `finish` | `biz.draft.write` / `biz.draft.submit` / `biz.revision.revise` |
| 执行位置 | 服务器**进程内**直接调 `ControlPlane.call()` | MCP 只发 HTTP，写在 API 进程内过网关 |
| 幂等键 | `(tool, args)` 摘要 `_idem` | 业务键 `{task}:{rev}` / `{task}:{rev}:submit` |
| 只读工具 | 直连 lab 实现，不产 journal | 直连 API `GET` 或本地文件，不产 journal、不写 links |
| 一调用一行 | `tool_calls` 由 `ControlPlane` 复用行号 | `tool_calls` 由网关复用行号（业务层先按同参查已提交行） |
| DSH 调用号 | 无（靠 `(tool,args)` 去重） | `_dsh` 显式对齐，缺省降级为 `heuristic` |

相同点：stdio 单进程、写必须过网关七步、`verify` 独立读回（工具自报成功不算成功）、
只读调用不产生审计/轨迹噪声。

## 契约自测

```powershell
python -m pytest tests\test_business_mcp.py -q     # 49 例：工具面/幂等/越权/透传/links/落账/状态前置/幂等重放计量/stdio 握手
python -m pytest tests\test_api_scenarios.py -q    # 旧 14 条场景 path 语义不变 + openapi 计数
python policy\compile_rego.py --check              # policy.yaml 与 rego 产物一致
```
