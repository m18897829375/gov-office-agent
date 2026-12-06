# WP13-B3 证据：业务工作台能看到并继续 AI 会话（会话面板 + 继续修改 + 附件 + 审核证据）

本目录是 **B3** 的现场证据。改动面：`web/**`、`api/scenarios.py`、`scenarios/service.py`、
`scenarios/dsh_generator.py`（只加 instruction/材料入 prompt）、对应测试与 README。
**未改** `deploy/**`、`src/**`、`dsh/profile/**`、`dsh/skills/**`、历史 runs/评测集、`api/openapi.json`。

**结论**：在真实 DSH 会话（`engine=dsh`、`mock=false`、6017 在线）上，浏览器等价的同序 HTTP 走查
**26 步全绿**：起草 → 看会话 → 加材料（含拒绝路径）→ 继续修改（新 revision）→ 提交 →
待审时改/加材料被 409 拦 → 审核人驳回 → 起草人继续修改 → 提交 → 批准 → 定稿；
**会话/任务/审计 join 100%**。全量 pytest **1020 passed / 0 failed / 0 skipped**（基线 992，+28）。

## 1. 改了什么

| 文件 | 改动摘要 |
|---|---|
| `api/scenarios.py` | 新增两个**加性**端点：`POST /v1/scenarios/tasks/{id}/messages`（继续修改）、`POST /v1/scenarios/tasks/{id}/materials`（文本材料）；`MaterialRejected → 400 + details.reason`；`scan_dsh_sessions` 每条会话加 `instruction / material_doc_ids / target_revision / dsh_call_id / event_items / event_items_truncated / evidence_files / stderr_tail`（老字段不变）；两个新端点 `include_in_schema=False`，openapi path 计数仍 32 不变 |
| `scenarios/service.py` | `add_message()`（指令 → 新 revision，可选提交；`pending_review`/`approved` 一律 409；AI 已自行提交时复用待审单）、`add_material()`（纯文本材料 → 任务输入 `references`）、`list_materials()`、`_generate()`（按签名分派 `instruction`/`materials`，老生成器退回 feedback）、`_persist_input()`、`materials_view()`、`_enrich()` 暴露只读 `materials` + `material_limits`、`task_sessions()` 的 `session` 摘要加 `instruction`/`material_doc_ids` |
| `scenarios/dsh_generator.py` | `generate()/prompt_for()/_run_dsh()` 加 `instruction`、`materials`（默认空 → prompt 与 B2B 逐字相同）；任务书新增 `## 本轮指令`、`## 本轮材料` 两块；`meta.json` 记 `instruction` / `material_doc_ids`（空值不写） |
| `web/task.html` | 任务详情新增「AI 会话」卡片：摘要行 / 会话列表 / 事件流 / 本轮指令与材料 / 证据与产物文件 / 失败红框；「继续修改（给 AI 的指令）」表单；「附件（文本材料）」表单 + 材料列表 |
| `web/app.js` | `loadTaskSessions()`、`renderSessionPanel()`、`renderMaterialList()`、`sendMessage()`、`addMaterial()`、`bindSessionPanel()`；`loadTask()` 同时拉 `/sessions`；按钮按状态机置灰并说明原因 |
| `web/style.css` | 会话面板样式（两列、会话条目、事件流高度、材料行），无外网字体/CDN |
| `web/README.md` | 新增 §2「第 3.1 步」操作步骤、面板能力、B3 契约测试、已知边界 |
| `api/README.md` | 端点表 + 语义要点补 B3 两个端点与 `/sessions` 的新字段 |
| `scenarios/README.md` | 新增 §4.2（instruction / 材料口径、证据边界、不加的东西），目录表补 B3 |
| `mcp/README.md` | 新增「B3：指令与材料不进工具面（仍是 6 个工具）」 |
| `tests/test_b3_messages_materials.py` | 新增 **22** 例（messages/materials/会话证据） |
| `tests/test_web_contract.py` | 新增 **3** 例（面板 DOM、app.js 接线、按页面顺序的 HTTP 走查 + 审计 join） |
| `tests/test_dsh_generator.py` | 新增 **3** 例（prompt 带指令/材料、默认不变、meta 证据） |

## 2. API 契约（加性）

### 2.1 `POST /v1/scenarios/tasks/{task_id}/messages`

```jsonc
// 请求
{"instruction": "把正文第三段改成三点式，并补一句依据材料第十条", "submit": false}
// 200
{"task_id": "task-0001", "revision": 3, "parent_revision": 2,
 "session_id": "session-826e…", "dsh_session_id": "session-826e…", "state": "pending_review",
 "instruction": "…", "submitted": true, "review_id": "review-0001",
 "source": "revised", "model": "dsh", "mock": false, "generation_status": "committed"}
```

| 状态 | 行为 |
|---|---|
| `draft` / `rejected` / `final` | 起新 revision（`final` 起新周期，旧 final 只读） |
| `pending_review` / `approved` | **409 `state_conflict`**（先走人审，系统不绕审） |
| `expired` | 409（只能 resubmit） |
| 非创建人 / 跨租户 | 403 / 404（与 `GET /tasks/{id}` 同口径） |
| `instruction` 空 / >4000 字 | 400 / 422 |
| `submit=true` 且 AI 已在会话里提交 | 200，**复用该待审单**（不重复提交） |

**不含**：`biz_finalize`、approve、自动定稿、绕过人审。响应字段里只有 revision/会话/状态。

### 2.2 `POST /v1/scenarios/tasks/{task_id}/materials`

```jsonc
// 请求
{"name": "补充材料.md", "text": "第十条 项目申报材料须经县政府审定后报县发展改革局备案。"}
// 200
{"task_id": "task-0001", "state": "draft", "doc_id": "mat-001",
 "materials": [{"doc_id": "ref-001", "name": "《…》", "chars": 70, "digest": "sha256:…"},
               {"doc_id": "mat-001", "name": "补充材料.md", "chars": 28, "digest": "sha256:…"}],
 "total": 2,
 "limits": {"max_files": 3, "max_chars": 8000, "max_name_chars": 200,
            "extensions": [".txt", ".md", ".markdown", ".text"],
            "states": ["draft"], "kind": "text"}}
```

| 情形 | 结果 |
|---|---|
| 非 `draft`（`pending_review`/`approved`/`rejected`/`final`） | **409 `state_conflict`** |
| 非创建人 / 跨租户 | 403 / 404 |
| 非 S2 | 400 `material_scenario_unsupported` |
| 扩展名不在白名单（如 `.exe`） | 400 `material_type_denied` |
| 名称带路径 / 控制字符 | 400 `material_name_invalid` |
| 含 NUL / 非法 UTF-8 | 400 `material_encoding_invalid` |
| 正文全空白 | 400 `material_empty` |
| 每篇 >8000 字 | 422（请求体 schema）/ 400 `material_too_large`（服务层再挡一次） |
| 已有 3 篇 | 400 `material_limit_reached` |

材料写进**任务输入 `references`**（`ReviewStore.update_task`；review 域没有公开的输入更新入口，
B3 不改 `review/**`），因此下一次 `revise` 的 prompt 与确定性校验读到的都是同一份材料。
**不是上传接口**：`name` 只作标题，不落文件系统、不解析、不做 OCR/PDF/Word。

### 2.3 `GET /v1/scenarios/tasks/{task_id}/sessions`（B3 加性字段）

每条会话新增：`instruction`、`material_doc_ids`、`target_revision`、`dsh_call_id`（= `task:rN`）、
`event_items`（`{type, tool, call_id, status, text}`，前 200 条、每条 ≤240 字符）、
`event_items_truncated`、`evidence_files`（`prompt.txt/events.jsonl/stderr.log/meta.json/session.v4.jsonl`
中存在的）、`stderr_tail`（仅失败会话）。任务详情 `sessions` 与 `/sessions` 用同一份扫描结果。

## 3. UI 操作步骤（手点）

1. 起服务：`powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_web.ps1`
   （默认 `-Engine dsh`；本目录验收用 `python scripts\web_server.py --port 3082 --engine dsh`
   + `GOV_SCENARIO_RUN_ROOT=_wp13_b3\web-run`）。
2. 起草人（clerk-01）建 S2（勾「仅模型原文（不装配）」= `assemble=false`）→ 任务详情 `draft`。
3. 看「AI 会话」面板：摘要（会话数/最新 session_id/阶段/耗时/工具调用数/事件数/profile/生成状态）、
   点会话看事件流（`tool_call / tool_result / text`）、右侧「本轮指令 / 材料」、
   「证据 / 产物文件」；失败会红框显示 `exit_code` + stderr 末尾。
4. 「附件（文本材料）」填文件名（`.md`）+ 正文 → **添加材料** → 材料列表显示 `mat-001`、`2/3 篇`。
5. 「继续修改（给 AI 的指令）」写指令 → **继续修改**（可勾「改完顺便提交审核」）→
   新 `rN`；若 DSH 会话按契约自行提交，页面显示 `pending_review` + 审批单号。
6. 待审/已批准时两个按钮置灰并写明「须先走人审」；服务端仍会 409 兜底。
7. 审核人（reviewer-01）打开同一任务：能看到会话证据（含本轮指令与材料）、`diff`、`校验`、
   `审批记录`（`reviewer_id / reason_code / decided_at`）。

## 4. HTTP / 浏览器证据

### 4.1 同序 HTTP 走查（真实 DSH 会话）

- 脚本：[`http_accept.py`](http_accept.py)（页面调用顺序；3 次 DSH 会话）
- 结果：[`http-accept.json`](http-accept.json)（`ok=true`、`failures=[]`）、控制台 [`http-accept.log`](http-accept.log)

| 步 | 调用 | 结果 | 耗时 |
|---|---|---|---|
| 05 | `POST /v1/scenarios/tasks`（S2，`assemble=false`） | 201，`draft`，`head=r2` | **29.53 s**（DSH 会话 1） |
| 07 | `GET /tasks/{id}/sessions` | `sessions=1`、`generation_status=committed` | 0.03 s |
| 08 | `POST /materials` | 200，`mat-001`，`total=2` | 0.03 s |
| 09 | `POST /materials`（`.exe`） | **400** `material_type_denied` | 0.00 s |
| 10 | `POST /messages`（指令 1，`submit=false`） | 200，`r3`、`pending_review`（AI 自行提交 `review-0003`） | **23.12 s**（DSH 会话 2） |
| 12/13 | 待审时 `POST /messages` / `POST /materials` | **409 / 409** `state_conflict` | 0.01 / 0.03 s |
| 15 | `POST /reviews/review-0003/decide`（reject `要素缺失`） | 200 `rejected` | 0.06 s |
| 16 | `POST /messages`（指令 2，`submit=true`） | 200，`r4`、`pending_review`、`review-0004` | **34.81 s**（DSH 会话 3） |
| 17 | `POST /reviews/review-0004/decide`（approve） | 200 `approved` | 0.08 s |
| 18 | `POST /finalize` | 200 `final`，`final_revision=4` | 0.09 s |
| 20–26 | `diff` / `revisions/4` / `sessions` / `events?follow=0` / 两条审计链 / `trajectory` | 全 200 | ≤0.05 s |

### 4.2 join / 审计（`http-accept.json → join`）

```json
{"task_id": "task-0002", "engine": "dsh", "engine_mock": false,
 "sessions_total": 3, "revisions": [1, 2, 3, 4], "final_revision": 4,
 "sessions": [
   {"label": "S2-initial-01", "dsh_call_id": "task-0002:r1", "stage": "initial", "target_revision": 1,
    "tool_calls": 12, "elapsed_s": 29.313, "instruction": null, "material_doc_ids": []},
   {"label": "S2-revise-02", "dsh_call_id": "task-0002:r3", "stage": "revise", "target_revision": 3,
    "tool_calls": 6, "elapsed_s": 22.891,
    "instruction": "把正文第三段改成三点式，并补一句依据材料第十条",
    "material_doc_ids": ["ref-001", "mat-001"]},
   {"label": "S2-revise-03", "dsh_call_id": "task-0002:r4", "stage": "revise", "target_revision": 4,
    "tool_calls": 10, "elapsed_s": 34.515,
    "instruction": "按驳回意见补齐联系方式块，其他不要改",
    "material_doc_ids": ["ref-001", "mat-001"]}],
 "review_audit_kinds": ["revision.created", "revision.created", "revision.created",
   "review.submitted", "review.decided", "revision.created", "review.submitted",
   "review.decided", "task.finalized"],
 "control_task_ids": ["task-0002"], "tool_executed": 7, "diff_stats": {"added": 0, "removed": 1}}
```

- **会话 join**：3 条会话全部 `business_task_id == task-0002`，`_dsh.call_id` 逐条等于 `task-0002:rN`；
  4 个 revision 全部被会话覆盖（`target_revision <= revision`），head `r4` 正好由最近一次会话写出。
  说明：**r1/r2 都出自会话 1**（模型在同一会话里重写了一次），因此 join 用"覆盖"而不是"N↔N 一一对应"，
  这是 DSH 路径的真实形态（B2B 只要求"写工具 1:1 于非 dedup 轨迹"，不要求会话数等于 revision 数）。
- **指令/材料证据**：两条指令分别出现在对应 revise 会话的 `meta.json.instruction`；
  `mat-001` 同时出现在任务输入 `references` 与两条 revise 会话的 `material_doc_ids`。
- **审计 join**：review 链 9 事件全部 `task_id=task-0002`、`X-Chain-Ok=true`，
  `review.decided` 两条分别是
  `{"decision":"reject","reason_code":"要素缺失","reason_text":"缺少标准联系方式块（联系人/联系电话）","reviewer_id":"reviewer-01","reviewer_role":"reviewer","review_id":"review-0003","revision":3}` 与
  `{"decision":"approve","reviewer_id":"reviewer-01","reviewer_role":"reviewer","review_id":"review-0004","revision":4}`；
  control 链 14 事件、其中 `tool.executed` **7** 条，`task_id` 集合 = `{task-0002}`。
- **两轮独立通过**：最终代码上连跑两次（`task-0001` 与 `task-0002`，各 3 个 DSH 会话）都是 26/26 全绿、join 一致；第一轮原始记录存档为 [`http-accept-run1.json`](http-accept-run1.json) / [`http-accept-run1.log`](http-accept-run1.log)。
- 逐会话原始 meta：[`b3-sessions.json`](b3-sessions.json)（由 [`inspect_sessions.py`](inspect_sessions.py) 只读汇总）
  与 `web-run/dsh/<label>/meta.json`、`events.jsonl`、`prompt.txt`、`stderr.log`。

### 4.3 浏览器（可选，非唯一证据）

Agent 浏览器（独立 profile，不影响用户窗口）打开同一任务：

- [`b3-task-page-top.png`](b3-task-page-top.png)：起草人视角（最终一轮 `task-0002`） —— 任务头 + 「AI 会话」摘要
  （`会话 3 个 · 最新 session-021bf15f… · 阶段 revise · 34.5s · 10 次工具调用 · 事件 47 条 · profile=biz · 生成状态 committed`）+ 会话列表 + 本轮指令/材料。
- [`b3-task-page-panel.png`](b3-task-page-panel.png)：事件流（`[session]/[status]/[tool_call] skill/[tool_result] …`）、
  证据与产物文件（`prompt.txt 9846 B` … `final.md`、`r4/r3 draft.md`）、「继续修改」表单、
  「附件」表单（`final` 状态下按钮置灰，提示"只有草稿（draft）能加材料"）+ 材料 `2/3 篇`。
- [`b3-task-page-reviewer.png`](b3-task-page-reviewer.png)：审核人视角（`reviewer-01 · reviewer`）
  看到同一份会话证据与审批记录（`review-0003 reject 要素缺失` / `review-0004 approve`）。

> 说明：同一 run root 上第二次启动服务时，会话目录名（`S2-initial-01` / `S2-revise-0N`）会从头编号，
> 因此 `web-run/dsh/` 里的 meta/events 是**最后一轮**（`task-0002`）的；第一轮（`task-0001`）的
> join 数字保存在 [`http-accept-run1.json`](http-accept-run1.json) 里（当时的 session_id 与耗时是该轮实测）。

## 5. pytest

| 轮次 | 结果 | 日志 |
|---|---|---|
| 改动前基线 | **992 passed**（120.10 s） | [`b3-pytest-baseline.log`](b3-pytest-baseline.log) |
| 改动后（首轮） | 1019 passed（130.71 s） | [`b3-pytest-1.log`](b3-pytest-1.log) |
| **最终代码 + 全部文档改动后** | **1020 passed / 0 failed / 0 skipped**（134.75 s，真实 exit code 0） | [`b3-pytest-final.log`](b3-pytest-final.log) |

新增 28 例 = 22（`tests/test_b3_messages_materials.py`）+ 3（`tests/test_web_contract.py`）
+ 3（`tests/test_dsh_generator.py`）。**未改** B2B 断言/阈值，**未改** `src/**`。

复算：

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1
$env:PYTHONPATH='src'
cmd /c "python -m pytest tests -q > _wp13_b3\b3-pytest-final.log 2>&1"; echo $LASTEXITCODE   # 0
python -m pytest tests/test_b3_messages_materials.py tests/test_web_contract.py -q
```

## 6. 现场失败与修法（如实披露）

| 轮次 | 现象 | 根因 / 修法 |
|---|---|---|
| `http-accept-attempt1` | 建完任务直接 409（materials/messages/submit 全被拦） | 用 `assemble=true` 建 S2 时，**DSH 会话自己提交了** → 任务已 `pending_review`。改用 `assemble=false`（正文模式，校验不过模型不会提交）→ `draft`。这一轮反而证明了 409 门禁真的在拦 |
| `attempt2` | 建任务 409 `idempotency_conflict` | 同一个 `Idempotency-Key` 换了 body。改为按时间戳生成 key |
| `attempt3` | 第二次 `/messages {submit:true}` 409 `illegal transition: state=pending_review action=submit` | DSH 会话已自行提交，`add_message` 又提交一次。**修代码**：`submit=true` 且已在 `pending_review` 时复用待审单（`scenarios/service.py::add_message`），并补锁定测试 `test_messages_submit_is_idempotent_when_ai_already_submitted` |
| `attempt4` | `dsh_call_id=None` | 服务进程仍在跑旧代码（新增字段未加载）。重启 web server 后通过 |

`attempt1–3` 的日志与 JSON 保留在 [`http-accept-attempt1.json`](http-accept-attempt1.json)、
[`http-accept-attempt3.json`](http-accept-attempt3.json) 与对应 `.log`；旧 run 根
`web-run-attempt1to3/` 也保留（不覆盖历史）。

## 7. 未做 / 边界

- **材料是 v0 文本材料**：只收纯文本（`.txt/.md/.markdown/.text`、≤3 篇、每篇 ≤8000 字），
  不做 PDF/Word/OCR/解析，不落文件系统，不提供上传/执行入口。
- **材料变更没有独立审计事件**：`review/audit.py` 的 `REVIEW_KINDS` 与 `src` 的 `AuditKind` 都是闭集，
  B3 不改这两处；可核的是任务输入 `input_json`、会话 `meta.json.material_doc_ids`、
  以及每次 revise 的 `revision.created`。
- **只支持 S2 加材料**：S1 的 `documents` / S3 的 `transcript` 口径不同，不做"任意文本硬塞"。
- **事件流有界**：API 只回前 200 条、每条 ≤240 字符；完整事件在
  `web-run/dsh/<label>/events.jsonl`（页面不提供下载/执行）。
- **session↔revision 不是一一对应**：模型可能在同一会话里重写多版（本例 r1/r2 同会话），
  join 口径是"每个 revision 被某会话覆盖 + head 由最近会话写出"。
- 未跑 `deploy/**` 打包、未重跑 Linux 侧、未改 `dsh/profile|skills`、未使用真实政务数据。

## 8. 本目录文件

| 文件 | 内容 |
|---|---|
| `http_accept.py` | 浏览器等价的同序 HTTP 走查（可重跑：`python _wp13_b3/http_accept.py --base http://127.0.0.1:3082`） |
| `http-accept.json` / `http-accept.log` | **最终通过**的 26 步结果 + join 证据 |
| `http-accept-attempt{1,3}.json` / `*.log` | 失败轮原始记录（§6） |
| `b3-sessions.json` | 3 条 DSH 会话的证据汇总（call_id/instruction/materials/事件类型/工具序列） |
| `inspect_sessions.py` | 只读汇总脚本（不改任何 run 产物） |
| `b3-task-page-{top,panel,reviewer}.png` | Agent 浏览器截图（起草人 / 面板下半 / 审核人） |
| `b3-pytest-baseline.log` / `b3-pytest-1.log` / `b3-pytest-final.log` | 全量回归三轮 |
| `web-run/` | 最终验收的 run 根：`review.db` / `artifacts/` / `audit.jsonl` / `review_audit.jsonl` / `dsh/<label>/` |
| `web-run-attempt1to3/` | 失败轮的 run 根（保留不删） |
