# 08-对外 API 与多模型适配

> 定位：把"CLI + 脚本 + env flag"变成**有契约的产品接口**，让 UI / OA / SSO 能接，让模型可替换、可降级、可回滚。
> T1 判定：**混合**（FastAPI 105,052★ MIT + LiteLLM 63,755★，**打包必须排除 `litellm/enterprise/`**；DSH `api-*` 族）；契约、密级路由、发布治理、离线部署自研。

---

## 1. 设计原则

1. **契约先行**：`api/openapi.yaml` 是唯一事实源，代码由它生成/校验，不靠口头约定。
2. **幂等**：所有创建型接口接受 `Idempotency-Key`；同 key 同 body 返回同一资源，同 key 异 body 返回 409。
3. **密级随请求走**：密级来自 OIDC token 的 claim，不由请求体自报；服务端按密级裁剪可见字段与可选模型。
4. **审批是一等状态**：需要审批的操作返回 `202 + pending_approval`，不是阻塞 HTTP 连接。
5. **流式与回调并存**：交互式（SSE）与批处理（webhook）都要支持。
6. **错误可机器处理**：错误码稳定、可枚举，`error.code` 不允许自由文本。

---

## 2. 接口清单（v1）

| 方法 | 路径 | 用途 | 幂等 | 密级 |
|---|---|---|---|---|
| POST | `/v1/sessions` | 创建会话（绑定 tenant/user/clearance） | 是 | 任意 |
| GET | `/v1/sessions/{id}` | 会话详情（不含正文以外的敏感字段） | — | 按 token |
| POST | `/v1/tasks` | 创建任务（场景、输入、预算、自治级别） | 是 | 任意 |
| GET | `/v1/tasks/{id}` | 任务状态（含 `status`、`blocked_reason`） | — | 按 token |
| GET | `/v1/tasks/{id}/events` | SSE 事件流 | — | 按 token |
| POST | `/v1/tasks/{id}/cancel` | 取消（幂等） | 是 | 按 token |
| GET | `/v1/approvals` | 待办审批队列（按 approver 过滤） | — | ≥审批角色 |
| POST | `/v1/approvals/{id}/decide` | 批准/拒绝（带理由） | 是 | ≥审批角色 |
| POST | `/v1/files` | 上传（返回 content hash） | 是 | 任意 |
| GET | `/v1/files/{hash}` | 下载（密级校验） | — | 按文件密级 |
| POST | `/v1/feedback` | 用户反馈（评分/纠错） | 是 | 任意 |
| GET | `/v1/models` | 可用模型与健康状态 | — | 任意 |
| GET | `/v1/healthz` `/v1/readyz` | 存活/就绪 | — | 无鉴权（内网） |
| GET | `/v1/meta` | 版本与四指纹（见 §5） | — | 任意 |

> **2026-11-24 修订（T23 / M6-b 实现口径，不改变本表的上表契约）**：
> 已实现 `GET /v1/approvals`（`status`/`limit`/`offset`；按 approver 角色过滤，非 reviewer/admin → 403）、
> `POST /v1/tasks/{id}/cancel`（**幂等**：重复取消 200 且 `cancelled=0`；已有已决审批或已执行调用 → 409）、
> `GET /v1/tasks/{id}/events`（SSE，`Last-Event-ID` 续传；流末 `event: end`）。
> SSE 事件映射固定为：`decision.made→tool.call`、`tool.executed|tool.failed|verify.failed|compensation.applied→tool.result`、`approval.requested→approval.requested`、`approval.resolved→approval.resolved`、任务终态→`task.done`、流末→`end`。
> 尚未实现：`/v1/sessions*`、`/v1/files*`、`/v1/feedback`、`/v1/meta`、webhook 回调、`model.delta` 流式增量、多模型 fallback。

> **2026-11-24 修订（T31 / T-20：用量与预算熔断）**
>
> - **新增 `GET /v1/usage?tenant=`**：返回当日 `tokens_in / tokens_out / tokens / cost / charges / limit{daily_tokens,daily_cost,warn_at} / ratio / status / reasons`；默认查本租户，**跨租户需 `admin`**（否则 403 `policy_denied`）；未配置预算时 `limited=false`、`reasons=["no_budget_configured"]`。
> - **响应头 `X-Budget-Warning: <ratio>`**：租户日预算达到 `warn_at`（默认 0.8）时出现在工具调用与审批执行的响应上。
> - **429 `budget_exhausted` 的 `details.scope` 有两种**：`scope=tenant`（租户日预算用尽，调用**不会执行**、不产生 `tool_calls` 行）与 `scope=task`（任务 `budget.max_tokens` 用尽）；审批执行前也会复查租户预算。
> - **任务级 `budget.max_tokens` 现在会强制**（此前该字段只存不判）：累计 tokens 达到上限 → 429 `details.scope=task`。
> - **计费口径**：`TrajectoryRecord` 只有 tokens 总数，成本按 **output 单价**折算（`token_split=output_only`）；模型无单价时 `cost_unknown_calls` 计数、成本记 0，不猜。
> - 实现与证据：`obs/cost.py`、`obs/budgets.yaml`（`calibrated:false`）、`obs/sample.py`（采样/脱敏 CLI）、`scripts/cost_report.py`、`obs/evidence/`。

**任务模型（核心资源）**

```json
{
  "id": "task_...",
  "session_id": "sess_...",
  "scenario": "policy_qa|doc_draft|minutes|proofread|extraction",
  "status": "queued|running|pending_approval|blocked|done|failed|cancelled",
  "autonomy_level": "read_only|approve_each_write|audited_autonomy",
  "budget": {"max_tokens": 20000, "max_cost": 0.5, "max_steps": 30},
  "blocked_reason": null,
  "result": null,
  "trace_id": "tr_...",
  "fingerprints": {"model_id":"...","prompt":"...","policy":"...","tools":"..."}
}
```

**SSE 事件类型**：`model.delta`、`tool.call`、`tool.result`、`approval.requested`、`task.done`、`error`。事件带 `seq`，断线重连用 `Last-Event-ID` 续传。

**回调（webhook）**：注册时给 URL + secret；投递带 `X-Signature`（HMAC-SHA256 over body+timestamp）；**至少一次投递 + 事件去重**（`event_id`）；失败按 1s/5s/30s/5m/30m 退避，24h 后进死信。

---

## 3. 错误码

| HTTP | code | 场景 |
|---|---|---|
| 400 | `invalid_request` | 参数缺失/类型错 |
| 401 | `unauthenticated` | 无/过期 token |
| 403 | `policy_denied` | PDP 拒绝（附 `matched_rule` 与 `policy_fingerprint`） |
| 403 | `clearance_exceeded` | 请求密级高于 token claim |
| 404 | `not_found` | 资源不存在或不可见（不区分，防枚举） |
| 409 | `idempotency_conflict` | 同 key 异 body |
| 409 | `state_conflict` | 状态机不允许（如已取消的任务再批准） |
| 422 | `schema_invalid` | 工具/任务 schema 校验失败 |
| 429 | `budget_exhausted` | 命中预算熔断（附剩余额度） |
| 502 | `upstream_unavailable` | 模型/工具上游不可达 |
| 503 | `model_unavailable` | 路由无可用模型 |
| 504 | `tool_timeout` | 工具超时（可重试标记） |
| 500 | `internal` | 未分类（必须带 `trace_id` 便于查） |

> 审批不是错误：返回 `202 Accepted`，body `{"status":"pending_approval","approval_id":"apv_..."}`。

---

## 4. 鉴权与密级

- **认证**：OIDC（Keycloak）Bearer token；本地试点可用静态 token 但必须走同一中间件。
- **claim**：`sub`（user_id）、`dept`、`roles[]`、`clearance`（`public|internal|sensitive|secret`）、`tenant_id`。
- **授权**：每个端点先做角色检查，再对具体资源做密级检查；工具调用另走 PDP（[02](./02-缺口与工程项.md) §F）。
- **字段裁剪**：低密级 token 读不到高密级任务的正文，只返回摘要与状态。
- **审计**：所有读写接口写 `decision.made`（含 `endpoint`、`verdict`）；不记录正文。

---

## 5. 多模型适配

### 5.1 模型注册表（`models.yaml`）

| 字段 | 说明 |
|---|---|
| `id` | 对外模型名（与 DSH `llm-pi-ai` 的 model id 对齐） |
| `provider` | `openai-completions` 等 |
| `base_url` | 如 `http://127.0.0.1:6017/v1`（经隧道/网关） |
| `context_window` / `max_tokens` | 与 vLLM 实际一致（当前 `moe-a3b`：65,536 / 8,192） |
| `clearance_max` | 该模型允许处理的最大密级 |
| `cost_per_1k_in` / `cost_per_1k_out` | 成本归因（N） |
| `health` | 由健康检查刷新（见 5.3） |

### 5.2 路由规则（优先级从高到低）

1. **显式指定**：请求带 `model` 且当前角色允许 → 直接用；
2. **密级约束**：`model.clearance_max >= 请求密级`，否则剔除；
3. **场景默认**：`scenarios.yaml` 里每个场景的默认模型；
4. **成本/负载**：同条件下取 `cost` 低或当前排队短的；
5. **fallback 链**：主模型不可用时按配置顺序尝试，**只降级到允许的模型**（密级与场景能力都要满足）。

### 5.3 健康与熔断

- 健康检查：每 30s 探 `GET /v1/models`；连续 3 次失败标记 `unhealthy`；
- 熔断：连续 5 次 5xx/超时 → 打开 60s，半开探测 1 次；
- 降级：`model_unavailable` 时回落到同密级的次选模型；无可用模型返回 503 并写审计（**不得静默换成低密级模型**）。

### 5.4 与 LiteLLM 的关系

- **用 core**：多 provider 路由、重试、超时、预算钩子这些轮子不自己造；
- **排除**：打包脚本必须显式排除 `litellm/enterprise/`（MIT core + 商业目录，见 [00-选型调研.md](./00-选型调研.md) §2）；
- **不引入**：LiteLLM 的 UI/企业功能；我们的审批与审计不交给它。
- 备选：Portkey Gateway 13,432★ MIT（含 guardrails），若 LiteLLM 打包受限再切换（T1 判定为"非强制对比建议"）。

### 5.5 2026-11-24 修订（M6-c 落地口径）

**结论：多模型路由与 failover 在进程内自研（`api/routing.py`），不引入 LiteLLM/Portkey 作为生产组件。** 逐条依据：

1. **进程模型**：LiteLLM 是独立 sidecar；我们的审计 hash 链、PDP、幂等、补偿都在进程内（M1/M2），跨进程会让"一次调用一行、一条轨迹"的账目分裂；
2. **依赖与离线**：LiteLLM core 仍有 100+ 依赖与 `enterprise/` 商业目录（需裁剪），与政务内网离线包/升级窗口冲突；
3. **分层已定**：流量调度归 Pacer，且 E123/E124 已用同一引擎做过 LiteLLM Proxy / SMG router / Pacer 的三臂与五臂对比（结论：自研 Pacer 在调度语义与队列可控性上更优）；模型路由只剩"按序 + 熔断"一层，自研约 400 行；
4. **可回退**：`ModelRouter` 是协议；若将来需要多 provider，可加 `LiteLLMRouter` 适配器而不改 API 形状。

**实现口径（相对 §5.1–5.3 的差异，均已在代码与 `api/README.md` 落地）**：

- 注册表新增字段 `tier`（primary/backup）、`timeout_ms`、`enabled`；`max_clearance` 与 `clearance_max` 都可解析（后者为准）；
- **熔断默认 3 次失败 / 30 s 冷却**（§5.3 早期写 5 次 / 60 s；两者可由 `CircuitBreaker` 构造参数覆盖，本版按 3/30 落地）；
- **显式 `model` 密级不足 → 403 `clearance_exceeded`，不回退**（落 §5.3"不得静默降级"）；
- **4xx 不触发 failover**：直接 502 `upstream_unavailable` 且 `details.failover=false`；
- 任务元数据记录 `served_by` 与 `models_config` 指纹；`/v1/models` 返回每个模型的 `breaker` 状态；`/v1/healthz` 增 `router.{mode,ready,active,models,models_config_fingerprint}`；
- **备模型默认 `enabled: false`**：当前只有一台 vLLM，把备指到同一端点是假冗余；第二台就绪后再启用（`api/models.failover.yaml` 用于演练/测试）。



---

## 6. 发布治理

| 项 | 要求 |
|---|---|
| 版本化 | `model_id`、prompt、策略、工具清单、检索索引 五个对象各自版本号 |
| 指纹 | sha256 写入每次 `config.json` 与每条轨迹；`GET /v1/meta` 可查 |
| 灰度 | 按 `tenant_id` 哈希分流（如 10%）；灰度期同时记录分组指标 |
| 影子 | 同请求复制一份给候选模型，**只记录不返回**，用于对比（成本上限可控） |
| 回滚 | 保留上一版本指纹与安装包；回滚 = 切回指纹 + 重启，**≤5 分钟** |
| 冻结 | 发布窗口内冻结配置变更；变更必须带变更单 |

---

## 7. 验收命令

| 阶段 | 命令 | 期望 |
|---|---|---|
| M6 | `python -m pytest harness-v1/tests/test_api.py -q` | 契约测试全绿（含 401/403/409/429 负例） |
| M6 | `python harness-v1/scripts/api_smoke.py --base http://127.0.0.1:6040` | 全端点 2xx/202，SSE 能收 3 类事件 |
| M6 | `python harness-v1/scripts/fingerprint.py --check` | 四指纹一致且写入 `/v1/meta` |
| M6 | `python harness-v1/scripts/failover_drill.py --kill primary` | 60s 内切到备选模型，审计留痕，无静默降密级 |

---

## 8. 明确不做

- 不做前端 UI（只给契约与最小调试台）；
- 不做 SSO 之外的身份体系（不自建账号密码）；
- 不把 LiteLLM 的 UI/企业能力带进生产；
- 不在 API 层做业务裁决（裁决只在 PDP/网关）。
