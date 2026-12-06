# api/ — 对外 API v1（M6-b）

> 契约正本：`../08-对外API与多模型适配.md`。本包**只调用** `gov_harness`（M1）的公开接口。
> 本版（M6-b）在 M6-a 基础上收口三处耦合，并补齐审批队列 / 取消 / SSE；仍然**不启真实端口**也能验收（全部用 `TestClient`）。

## 端点与状态码

| 方法 | 路径 | 成功 | 主要失败 |
|---|---|---|---|
| POST | `/v1/tasks` | 201（首建）/ 200（幂等重放，带 `Idempotent-Replay: true`） | 400 缺 `Idempotency-Key`、409 `idempotency_conflict` |
| GET | `/v1/tasks/{id}` | 200 | 404 `not_found`（不存在与不可见不区分） |
| POST | `/v1/tasks/{id}/tool-calls` | 200（allow 且执行）/ 202（`pending_approval`） | 403 `policy_denied` / `clearance_exceeded`、422 `schema_invalid`、404 `not_found`、429 `budget_exhausted`、409 `state_conflict`（verify 失败 → blocked） |
| POST | `/v1/approvals/{id}/decide` | 200（`approved`+`executed` / `rejected`） | 403 审批角色不足、404、409（已决） |
| GET | `/v1/approvals?status=pending&limit=&offset=` | 200（分页队列） | 400 非法 status/limit、403 非审批角色 |
| POST | `/v1/tasks/{id}/cancel` | 200（`cancelled=N`；重复取消 `N=0`） | 404、409（已决/已执行/已结束） |
| GET | `/v1/tasks/{id}/events` | 200 `text/event-stream`（SSE） | 400 `Last-Event-ID` 非法、404 |
| POST | `/v1/tasks/{id}/resume` | 200（重放 pending，可 0 条） | 404 / 403 |
| GET | `/v1/tasks/{id}/trajectory` | 200 `text/x-ndjson` | 404 / 403 |
| GET | `/v1/audit/export?task_id=` | 200 `application/x-ndjson` + `Content-Disposition` | 401 / 403 |
| GET | `/v1/healthz` | 200（无鉴权，内网） | — |
| GET | `/v1/models` | 200 | 401 |

所有响应都带 `X-Request-Id`；错误体统一 `{"error":{code,message,request_id,details?}}`，`code` 取值见 `08 §3` 与 `errors.py`（白名单，不允许自由文本）。

## 鉴权（**静态 key stub**，非 OIDC）

- `Authorization: Bearer <key>` → `GOV_API_KEYS`（JSON：`key -> {user_id,tenant_id,roles[],clearance}`）；
- `GOV_API_DEV_SUBJECT=1` 时才允许 `X-Subject-JSON` 直传（**默认关闭**；测试用同一开关）；
- 无/错凭证 → 401；密级不足 → 403 `clearance_exceeded`；角色不足由 PDP 判 403 `policy_denied`；
- 密级随 token 走，**不由请求体自报**（08 §1.3）。

## 幂等

- 仅**创建型**接口需要 `Idempotency-Key`（本版 = `POST /v1/tasks`）；
- 同 key 同 body → 返回同一资源（200 + `Idempotent-Replay`）；同 key 异 body → 409 `idempotency_conflict`；
- 幂等信封存 `api.db` 的 `api_idempotency(scope,key,body_digest,resource_id,response_json)`。

## 审批：为什么是"两阶段"而不是"同步 202"

M1 网关的审批是**同步**的（`ctx.approver` 立刻返回并当场 resolve），没有异步审批状态机；
DSH 侧的异步审批由 L2 插件承担（E141）。API 作为第三个入口，采用：

1. `POST tool-calls` 命中 `require_approval` → **不调用网关**，在 `api_pending` 里保存**完整参数**
   （M1 的 `approvals` 表只存 `args_digest`，批准后无法重放），返回 202；
2. `POST /v1/approvals/{id}/decide`：
   - `reject` → `resolve_approval(rejected)` + 审计 `approval.resolved`，占位调用置 `denied`，**不执行**；
   - `approve` → 先 `resolve_approval(approved)` + 审计，然后以 **`GrantedOncePolicy`**（把这一次
     `require_approval` 收敛为 `allow`）+ **`autonomy=autonomous_with_audit`** 调用网关执行。

**为什么执行时必须用 `pre_approved`**：网关内 `apply_autonomy(approve_writes)` 会把任何
`ALLOW` 的写调用**再次升级**为 `require_approval`。M6-b 在 `src` 增加了一个**显式执行位**
`invoke(..., pre_approved=True)`：审批已由人完成时跳过二次升权，`decision.made` 照常落审计、
`reason` 以 `pre_approved:` 开头，**不会产生第二张审批单**。M6-a 的 `GrantedOncePolicy` 变通已删除。

执行位是 **fail-closed** 的：当策略裁决为 `require_approval` 时，`pre_approved=True` 必须同时给出
`approval_id`，且该审批单必须**存在、状态为 approved、`args_digest` 与本次参数一致**——否则 `ValueError`，
杜绝"无审批单的预批准旁路"。

## 已知耦合（M6-b 已全部收口）

1. ~~`gateway._validate` 是私有方法~~ → 网关新增公开 `validate_call()`（不写库、不发审计、不执行）；
2. ~~`GrantedOncePolicy` + `audited_autonomy`~~ → 网关 `pre_approved` 执行位；
3. ~~一次审批产生两行 `tool_calls`~~ → `invoke(..., call_id=<202 时的占位行>)` **复用同一行**，
   因此一次调用只有 **1 行 `tool_calls`、1 条 trajectory**（有测试锁定）。

仍留在 API 侧、但不属"耦合"的两点（设计选择）：

- 任务元数据（scenario/autonomy/budget/clearance）存 API 侧 `api.db`，因为 M1 `tasks` 表只有 tenant/user/status；
- 状态词表映射：M1 只有 `running|blocked|completed`，API 对外 `running|pending_approval|blocked|done`
  （`queued/failed/cancelled` 仍不产生；取消是"取消待批调用"，不改任务状态）。

## SSE 事件映射（`GET /v1/tasks/{id}/events`）

| 审计 `kind` | SSE `event` |
|---|---|
| `decision.made` | `tool.call` |
| `tool.executed` / `tool.failed` / `verify.failed` / `compensation.applied` | `tool.result` |
| `approval.requested` | `approval.requested` |
| `approval.resolved` | `approval.resolved` |
| （任务终态时追加） | `task.done` |
| （流末） | `end` |

每帧带 `id: <seq>`；断线重连带 `Last-Event-ID: <seq>` 从该序号之后续传。

## 多模型路由与 failover（M6-c）

`routing.py` 现在有两个实现：`SingleModelRouter`（单模型，兼容旧配置）与
**`FailoverRouter`（默认）**。`create_app()` 默认用 `FailoverRouter.from_path(models_path)`。

### 选择规则（对应 08 §5.2，顺序固定）

1. **显式 `model`**：请求体带 `model` 且该模型 `enabled` 且密级够 → 用它；
   - 未知模型 → 400 `invalid_request`；`enabled: false` → 503 `model_unavailable`；
   - **密级不够 → 403 `clearance_exceeded`，不回退到别的模型**（禁止静默降级密级）；
2. **密级过滤**：`model.clearance_max >= 请求主体密级`，否则不进候选；
3. **声明顺序**：`models.yaml` 的列表顺序即优先级（主 → 备）。

### 切换与熔断

- **只对上游故障切换**：`connection` / `timeout` / `server_error` → 记一次失败并尝试下一个；
- **4xx 不切换**：`UpstreamError("client_error")` 直接 502 `upstream_unavailable`
  （`details.failover=false`）——换模型只会把同一个请求错再犯一次；
- **熔断**：连续失败 **3** 次 → open，冷却 **30 s**；冷却后 half-open **只放一次**探测，
  成功闭合、失败重开。open 期间该模型被跳过并记 `skipped_circuit_open`；
- 每次路由产出 `attempts[]`（`model / status / error_kind / latency_ms`），
  `served_by` 写进任务元数据与响应 `model` 字段。

数值口径：08 §5.3 早期写"5 次失败 / 60 s"，本实现按任务口径取 **3 / 30**，
两者均可由 `CircuitBreaker(threshold=, cooldown_s=)` 覆盖（见 08 的 2026-11-24 修订）。

### 配置

- `models.yaml`：主 + 备两条。**备模型默认 `enabled: false`**——当前只有一台 vLLM，
  把备指到同一端点不是冗余；等第二台实例就绪再改 `base_url` 并置 `enabled: true`。
- `models.failover.yaml`：两份都启用的演练/测试配置（failover 全部用例基于它）。

### 为什么不引 LiteLLM（08 §5.4 的落地判断）

1. **进程模型**：LiteLLM 是独立 sidecar；我们的审计哈希链、PDP、幂等、补偿都在进程内
   （M1/M2），跨进程会让"一次调用一行、一条轨迹"的账目分裂；
2. **依赖与离线**：core 也有 100+ 依赖与 `enterprise/` 目录（许可需裁剪），
   政务内网离线包与升级窗口都吃不消；
3. **分层已定**：流量调度归 Pacer（E121–E124 已做 LiteLLM/SMG/Pacer 三臂与五臂对比，
   结论是自研 Pacer 在调度语义上更可控）；模型路由只是"按序 + 熔断"这一层，自研约 400 行；
4. **可回退**：`ModelRouter` 是协议；若将来确实需要多 provider 适配，可加一个
   `LiteLLMRouter` 适配器而不动 API 形状。

### 覆盖与验收

- 26 个用例在 `tests/test_api_routing.py`：候选过滤 4、熔断开合 5、切换语义 4、
  API 接线 6、注册表装配 3、其余边界；
- 全部离线：`call` 是闭包桩，不碰 6017、不启端口。

## 业务闭环场景 API（C3，加性）

在既有 13 条 path 之上新增 `/v1/scenarios/**`（14 条 path）；**旧 path / operationId / 状态码语义不变**。场景层的 PRD、JSON Schema、样例见 `scenarios/`；状态机/角色/幂等的领域实现见 `review/`。

| 方法 | 路径 | 说明 |
|---|---|---|
| POST/GET | `/v1/scenarios/tasks` | 创建（`Idempotency-Key` 必填；`scenario` ∈ S1/S2/S3；`input`/`submit`/`assemble`/`sla_hours`）/ 列表 |
| GET | `/v1/scenarios/tasks/{id}` | 详情（状态、revisions、reviews、`pending_review`、`allowed_actions`、`control.status`） |
| GET | `/v1/scenarios/tasks/{id}/revisions/{n}` | 单版正文/结构化输出/校验 |
| GET | `/v1/scenarios/tasks/{id}/diff?from=&to=` | 统一 diff + 增删行数 |
| POST | `/v1/scenarios/tasks/{id}/submit` | 提交审核 |
| POST | `/v1/scenarios/tasks/{id}/revise` | `mode=regenerate|manual`（manual 仅 S2） |
| POST | `/v1/scenarios/tasks/{id}/restore` | 回退到更早 revision |
| POST | `/v1/scenarios/tasks/{id}/finalize` | 定稿（幂等，返回同一 final） |
| GET | `/v1/scenarios/tasks/{id}/events` | SSE（`follow=0` 快照 / `follow=1` 跟随；`Last-Event-ID`） |
| GET | `/v1/scenarios/tasks/{id}/sessions` | 任务的 DSH 会话证据（只读；按 `business_task_id` 过滤，无会话 → `{"items":[],"total":0}`；`include_in_schema=False`，不进 openapi path 计数） |
| POST | `/v1/scenarios/tasks/{id}/messages` | **B3「继续修改」**：`{instruction, submit?}` → 新 revision。`draft`/`rejected`/`final` 可改（`final` 起新周期）；`pending_review`/`approved` → **409**；返回 `{task_id, revision, session_id, state}`；`include_in_schema=False` |
| POST | `/v1/scenarios/tasks/{id}/materials` | **B3 附件（纯文本材料）**：`{name, text}` → 写进任务输入 `references`，下一次 revise 带上。仅 `draft`、仅创建人、仅 S2、≤3 篇 / 每篇 ≤8000 字 / `.txt·.md·.markdown·.text` 白名单；返回材料列表；`include_in_schema=False` |
| GET | `/v1/scenarios/reviews` | 待审队列（仅 reviewer/admin） |
| POST | `/v1/scenarios/reviews/{id}/decide` | 批准/驳回（`reason_code` 固定枚举） |
| GET | `/v1/scenarios/audit?task_id=` | 人审审计链 NDJSON + `X-Chain-Ok` |
| GET | `/v1/scenarios/meta` | 场景/状态/迁移/原因码/角色/引擎指纹/`me` |
| GET | `/v1/scenarios/samples/{scenario}` | UI 一键载入合成样例 |

**语义要点**：

- 场景任务同时写 `rt.store` 与 `api_tasks`，既有 `GET /v1/tasks/{id}`、`/trajectory`、`/audit/export` 原样可用；
- 创建幂等复用 `api_idempotency`（`scope=scenario_tasks`）：同 key 同 body → 200 + `Idempotent-Replay`，异 body → 409；
- 自审（`submitter_id == reviewer_id`）→ 403 `policy_denied`，`details.reason="self_review_denied"`；不同审核人后到 → 409 `state_conflict`；
- S1 批准前重算引用核验，任一条不通过 → 409，`details.reason="citation_check_failed"`；
- `GET /v1/scenarios/tasks/{id}/sessions` 是 `include_in_schema=False` 的加性端点：只读扫描 DSH 证据目录（按任务过滤），**不改** openapi path 计数契约；
- **B3「继续修改」`POST /tasks/{id}/messages`**（加性、`include_in_schema=False`）：把 `instruction`
  （1–4000 字）交给 AI 起新 revision；`draft`/`rejected`/`final` 可改，`pending_review`/`approved`
  返回 **409 `state_conflict`**（先走人审，系统不绕审），非创建人 403；`submit=true` 时顺带提交
  （**只提交，不批准、不定稿**——本端点没有 `biz_finalize`/approve 能力；若 DSH 会话已按契约
  自行提交，则复用那张待审单，不重复提交）。指令会写进该次 DSH 会话
  的 `meta.json.instruction`，并与会话号、revision 一起出现在 `/tasks/{id}/sessions`；
- **B3 附件 `POST /tasks/{id}/materials`**（加性、`include_in_schema=False`）：v0 只收**纯文本**材料，
  写进任务输入 `references`（下一次 revise 的 prompt 会带上）；仅 `draft`（其余 409）、仅创建人（403）、
  仅 S2（400 `material_scenario_unsupported`）；篇数/字数/扩展名/编码白名单违反 → 400
  `invalid_request` + `details.reason`（`material_type_denied` / `material_too_large` /
  `material_limit_reached` / `material_encoding_invalid` / `material_name_invalid`）。
  **没有**任意文件系统/上传执行入口：`name` 只作标题，不落盘、不解析；
- `/tasks/{id}/sessions` 的每条会话在 B3 追加了 `instruction`、`material_doc_ids`、
  `event_items`（有界事件流：`tool_call`/`tool_result`/`text`，前 200 条、每条 ≤240 字符）、
  `evidence_files`、`stderr_tail`（失败时给 stderr 末尾）；老字段逐字段不变；
- 写产物走新工具 `scenario.write_artifact`（网关 `write` + 读回 verify + 幂等），一次写 = 1 行 `tool_calls` + 1 条 `kind="tool_call"` 轨迹；
- 人审审计是**独立链** `review_audit.jsonl`（原因：`AuditKind` 是 `src` 闭集，本项目不改 `src`），evidence 里与 gov 链合并、分别验链；
- 场景服务**懒初始化**：只有请求 `/v1/scenarios/**` 才建 `review.db`/注册工具，既有 628 用例不受影响；
- C3 默认 `FixtureGenerator`（`mock=true`，契约/UI 演示）；C5 注入真引擎生成器；`/v1/scenarios/meta` 的 `engine.mock` 可区分；
- 场景策略 `scenarios/policy.scenarios.yaml`（基础 5 条镜像 + 1 条 allow），**不改** `policy/policy.yaml`；
- `openapi.json` 仍 `m6-b/v1`（加性 path），旧 13 条 operationId 有测试逐条锁定。

**场景 API 的明确不做**：`/v1/files`、`/v1/sessions`、webhook、model token 流（与既有 `08` 的边界一致；场景 SSE 只承载 review/control 事件）。

## 与 08 的差距（本版**明确不做**）

- `POST /v1/sessions`、`GET /v1/sessions/{id}`；
- webhook 回调（`/v1/callbacks`）、`/v1/files`、`/v1/feedback`、`/v1/meta`；
- ~~多模型 fallback/熔断~~ → **M6-c 已实现**（见上节）；
- `model.delta` 流式增量（M1 网关不产生模型 token 流，SSE 目前只承载审计事件）。

## 本地验收（不启端口）

```bash
python -m pytest harness-v1/tests/test_api_auth.py harness-v1/tests/test_api_tasks.py \
                 harness-v1/tests/test_api_approvals.py harness-v1/tests/test_api_misc.py \
                 harness-v1/tests/test_api_close.py harness-v1/tests/test_api_routing.py -q
# 契约固化（可选，会写 api/openapi.json）
python - <<'PY'
import sys; sys.path.insert(0, "harness-v1/src"); sys.path.insert(0, "harness-v1")
from gov_harness.cli import build_runtime
from api.app import create_app
rt = build_runtime("harness-v1/runs/api_boot")
create_app(rt, api_keys={})
print("openapi written")
PY
```

真端口（生产/联调）用 `uvicorn api.app:...`，**本仓库不做**（TestClient 即可覆盖契约）。
