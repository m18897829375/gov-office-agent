# `obs` 观测层（D1：存储 + 摄取 + 树 + 校验）

把一次运行的**已有证据**（审计、journal、轨迹、引擎请求、DSH 事件、HTTP 记录）
归一成 8 类 span 存进 SQLite，再渲染成七层树、跑验收断言。
本层**不新增埋点**，只重排已有证据；唯一的例外是 `http.ndjson`（`run_e2e.py`
新增的 ASGI 旁路记录），因为没有它就没有任何"请求级"证据。

```
证据文件 ──► obs/ingest.py ──► obs/obs.db(4 表) ──► obs/trace_view.py   (七层树)
                                    └────────────► scripts/check_obs.py (验收断言)
```

---

## 1. 数据模型（`obs/store.py`）

SQLAlchemy 2.0 + SQLite，建库范式与 `review/store.py` 一致
（`DeclarativeBase` / `NullPool` / `journal_mode=WAL` / `busy_timeout=5000` /
`sessionmaker(expire_on_commit=False)`）。

| 表 | 主键 | 用途 |
|---|---|---|
| `obs_spans` | `span_id` | 8 类 span 的树节点 |
| `obs_links` | `(trace_id, gateway_call_id)` | DSH callId ↔ 网关 callId 的 join 结果（D4 才写；D1 只建表） |
| `obs_metrics` | 自增 `id` | 数值指标（`ts` 为 epoch ns） |
| `obs_events` | `id` | 离散事件（调用方给 id，重放幂等） |

索引：`obs_spans(trace_id, kind)`、`obs_spans(task_id)`、`obs_links(dsh_call_id)`、
`obs_metrics(name, ts)`。

`obs_spans` 列：`span_id / trace_id / parent_span_id / name / kind / start_ns / end_ns /
status / task_id / tenant_id / revision / attrs_json / source_refs_json / seq_in_source`。

`upsert_span` **幂等合并不覆盖**（同 `span_id` 再写入时）：

- `source_refs_json` 追加去重（`{source, run_id, row}`）；
- `attrs` 浅合并（新值覆盖同名键）；
- `start_ns` 取最小、`end_ns` 取最大（None 不参与）；
- `status` 取更严重者：`error > invalid > ok > pending`；
- `name/kind/trace_id/parent_span_id/task_id/tenant_id/revision/seq_in_source` 先到先得（None 可被补）。

---

## 2. 8 类 span

| kind | 语义 | 典型来源 |
|---|---|---|
| `http` | 一次 HTTP 请求 | `http.ndjson`（`HttpRecorder`） |
| `task` | 任务级合成 span（min start / max end 的子 span） | 摄取端合成 |
| `step` | 网关一次工具调用的生命周期（begin→commit） | `journal.ndjson`；`compensation.applied` |
| `phase` | 判定 / 校验 / 准入阶段 | `decision.made`、`verify.failed`、exec-audit |
| `tool` | 工具执行（含 DSH 侧工具调用） | `tool.executed/tool.failed`、DSH events |
| `llm` | 一次模型调用 | `requests.jsonl`、DSH session `step/start…step/end` |
| `approval` | 审批单（requested→resolved 同一条） | `approval.requested/resolved`、approval-audit |
| `revision` | 人审链的版本/提交/决定/定稿 | review 链 11 类 |

---

## 3. 命名规则

### `trace_id`

```
trace_id = "tr-" + (f"{namespace}-" if namespace else "") + task_id
trace_id = "tr-<run_id>-unattributed"          # 拿不到 task 的行
```

默认（无 `--namespace`）就是 `tr-task-0001`，与 `obs/trace_tree.py` 的
`TrajectoryRecord.trace_id`（`tr-task-0001`）同形，方便互相对照。

**当前库的命名空间布局**（`tr-task-0001` 故意留给带 http 的那条 trace）：

| run | `--namespace` | trace_id 形态 |
|---|---|---|
| `runs/e2e/d1-real-001` | （无，默认） | `tr-task-0001..0004`（含 http 层） |
| `runs/e2e/c5-real-003` | `c5r3` | `tr-c5r3-task-0001..0004` |
| `runs/e2e/c5-mock-002` | `mock` | `tr-mock-task-0001..0004` |
| `runs/demo_m1/approval` | `m1` | `tr-m1-task-0001` |

`requests.jsonl` 与 `http.ndjson` 没有 `task_id`，归属规则见 §5。

### `span_id`

```
span_id = sha256(trace_id, kind, source, key)[:16]      # \x1f 分隔，hex 前 16 位
```

同一份证据重复摄取得到同一 `span_id`，这是"重复 ingest 不产生重复 span"的**唯一依赖**
（实测：同一 run 第二次 ingest `spans_added=0`）。`source` 进入哈希，所以不同证据源
天然的不会互相覆盖。

| source | key |
|---|---|
| `gov`（审计/SSE 快照） | `f"{chain}:{task_id}:{seq}"`；审批单两条记录配对 → `f"{chain}:{task_id}:approval:{approval_id}"` |
| `journal` | `f"{phase}:{task_id}:{call_id}"`，`phase` 取 `begin`（无 begin 行时取 `commit`） |
| `llm` | `request_id` |
| `http` | `request_id`（缺失时 `f"{method} {path}#{row}"`） |
| `dsh-event` | `callId` |
| `dsh-session` | `f"{session_label}:{seq}"`（D4 起；同一业务 task 可能有 `initial` + `revise` 多个会话，用目录名区分才不会撞 key） |
| `exec-audit` / `approval-audit` | `f"{call_id}:{ts}"` / `f"{approval_id|call_id}:{ts}"` |
| `synthetic` | `task_id`（合成 task span） |

**DSH 会话的 `task_id`（D4 起）**：优先 `<run>/dsh/<label>/meta.json` 的
`business_task_id`（`task-0001`），读不到才退回目录名 `<label>`（D1 口径）。
因此 `dsh/S2-initial-01` 与 `dsh/S2-revise-02` 的 span 都落在 `tr-task-0001`。
理由与实测见 §13.8。

---

## 4. 逐源映射表（实现口径）

`ts` = 本地 naive ISO（`datetime.fromisoformat` + 补本机本地时区）；DSH session 的
`time` 是 epoch ms（`* 1_000_000`）。

| 源记录 | kind | name | start / end | 关键 attrs |
|---|---|---|---|---|
| `decision.made` | `phase` | `decide` | ts / ts | `verdict, reason, matched_rule, policy_fingerprint, paired_execution_row, paired_by="seq_adjacent"` |
| `tool.executed` | `tool` | 工具名 | `ts-latency_ms` / ts | `result_digest, latency_ms, dedup_hit, tokens, tool_call_id` + journal 补 `step, args_digest, session_id, idempotency_key` |
| `tool.failed` | `tool` status=error | 工具名 | ts / ts | `error_kind, retryable, attempt` |
| `verify.failed` | `phase` status=error | `verify` | ts / ts | `expected_digest, actual_digest, escalate_to` |
| `compensation.applied` | `step` | `compensate` | ts / ts | `status→resolution, compensation_tool, reason, trigger` |
| `approval.requested` | `approval` | `request` | ts / (resolved 的 ts) | `approval_id, required_role, requester` |
| `approval.resolved` | 并入同一条 | | | `approver, decided_at, reason`；`fields.status` 改名为 `resolution` |
| `review.submitted` | `revision` | `submit` | ts / ts | `review_id, revision, submitter_role, sla_ms=due_at-ts` |
| `review.decided` | `revision` | `decision` | ts / ts | `decision, reviewer_id, reason_code, revision` |
| `revision.created` | `revision` | `revision.created` | ts / ts | `revision, parent_revision, source, content_digest, request_id` |
| `revision.restored` | `revision` | `revision.restored` | ts / ts | `from_revision, to_revision, source_revision` |
| `task.finalized` | `revision` | `finalized` | ts / ts | `revision, artifact_path, artifact_digest` |
| `finalize.denied`（D2） | `revision` **status=denied** | `finalize.denied` | ts / ts | `state, actor_id, revision`（与 `review.decided` 同构；越权定稿尝试留痕） |
| 其余 6 类 review kind | `revision` | = kind 原文 | ts / ts | 整行 `fields` 摊平 |
| `journal` begin+commit | `step` | 工具名 | begin.created_at / commit.created_at | `call_id, step, idempotency_key, args_digest, result_digest, session_id, artifact, revision, phases, begin_missing, commit_missing` |
| `trajectory.ndjson` | （不新增 span） | | | 补 `trajectory_joined, traj_id, side_effect, attempt, clearance, protocol, verdict, error_kind, source_trace_id` |
| `requests.jsonl` | `llm` | `llm` | `ts-latency_ms` / ts | `model, mock, scenario, stage, ok, usage, prompt_tokens, completion_tokens, latency_ms, request_id, attribution` |
| DSH `tool_call` / `tool_result` | `tool` | 工具名 | None / None | `call_id, dsh_side=true, status, turn, step, input_digest` |
| DSH session `step/start…step/end` | `llm` | `step` | time / time | `usage{inputTokens,outputTokens,totalTokens}, model, provider, turn, step` |
| DSH session `tool/call` → `tool/result` | 回填 DSH tool span 的 start/end | | | 按 `callId` |
| `http.ndjson` | `http` | `f"{method} {path}"` | started_ns / ended_ns | `status, request_id, method, path, task_hint`（`task_hint` 由 `HttpRecorder` 逐级提取：响应体 JSON 的 `task_id`/`id`（NDJSON 取首行）→ query string 的 `task_id`/`id` → 路径 `/tasks/{id}`） |
| exec-audit 判定行 | `phase` | `l1.decide` | ts / ts | `verdict, rule, enforcement, egress, dsh_session_id, dsh_call_id, args_digest` |
| approval-audit 行 | `approval` | `l2` | ts / ts | `resolution, reason, approval_id, approver, dsh_call_id` |
| mcp-links 行 | （不建 span） | | | 写 `obs_links` |
| 合成 `task` | `task` | task_id | 子 span 的 min(start) / max(end) | `synthetic=true, child_spans` |

**父子关系**只写有证据的边：

- `journal` 的 `step` span 是它自己 `call_id` 对应的 `tool` / `phase` / `approval` span 的父
  （`journal.payload.call_id == audit.fields.tool_call_id`，精确 join）；
- `decision.made` 的父 = 与它配对的那次执行的 `step` span（配对条件：同 `chain+task+tool`
  且文件顺序上紧邻，不参与模糊匹配）；
- `revision` / `llm` span 无父节点，视图里挂到 `task` 下（`attach="implicit"`，**不是** orphan）；
- `parent_span_id` 指向不存在的 span 才算 `orphan=true`。

---

## 5. `requests.jsonl` 的 request_id 归属

`requests.jsonl` 没有 `task_id`。归属用**精确配对**：
`revision.created.fields.request_id` ↔ `requests.jsonl.request_id` → 该 revision 所在 task。

- 配对成功 → `trace_id = tr-[ns-]<task>`，`attrs.attribution="revision.created.request_id"`；
- 配对失败 → `trace_id = tr-<run_id>-unattributed`、`attrs.unattributed=true`，
  **照常计入 spans**，并在 `ingest-report.json` 的 `unattributed_llm` /
  `unattributed_llm_request_ids` 里列出（不静默丢弃）。

实测：`c5-real-003`、`c5-mock-002`、`d1-real-001` 各 5 条请求全部配对成功
（`manual-task-0004-2` 这类手工版本不产生引擎请求，故 6 条 `revision.created` 对应 5 条请求）。

---

## 6. 时长与 invalid 口径

- `end_ns` / `start_ns` 任一为 None → `duration_ms = null`、`attrs.duration_available=false`；
- `end_ns < start_ns` → `status="invalid"`、`attrs.invalid_duration=true`、
  `attrs.duration_available=false`，**`end_ns` 原样保留、不取绝对值、不伪造耗时**；
- 分位数用 nearest-rank（`ceil(q*n)-1`，与 `obs/trace_tree._percentile` 同一公式）。**分母只取
  `duration_ms is not None and duration_ms > 0` 的点**：0 ms 点事件（`revision` / `phase` /
  `approval` 这类点观测）照原样保留在树里、显示 `0.0 ms`，但不进分位数分母——否则
  p50 会被它们压成 `0.0`，看起来像伪造。`trace_view` 因此同时打印
  `duration_points`（入分母）与 `all_points`（全部有耗时点），并给**分 kind 耗时表**
  （每个 kind 的 `spans / duration_points / p50 / p95 / max`，md 与 json 都有）。

> `task` 行是合成 rollup（子 span 的 min/max 包络），与子 span 不独立；聚合 p95 会被它拉高，
> 看单层耗时用分 kind 表。

### 6.1 树的建法（**渲染期父子**，不改落库的 `parent_span_id`）

`obs/ingest.py` 落库的 `parent_span_id` 只写有证据的精确边（`tool`/`phase`/`approval`
挂到同一 `call_id` 的 journal `step`）。`obs/trace_view.py` 渲染时再按**时间包含**把整条
trace 拼成**一棵**七层树：

1. **根** = `kind=="task"` 的 span（多个取包络最大者）；没有 task 就取时间包络最大的 span；
2. **task 的直接子节点 = 全部 http span**（按 `start_ns` 升序）——16 条请求都挂在 task 下，
   不再与 task 平级；落在 task 包络外的 http 额外标 `[超出 task 包络]`；
3. **http 的子节点 = 被该 http `[start,end]` 完整包含的其它 span**
   （`step/phase/tool/llm/approval/revision`），按 `start_ns` 升序；
   被多个 http 包含（嵌套 / 边界相等）时归给**最内层**（区间最小；同宽取起点更晚者）；
4. **没被任何 http 包含的 span** → 挂到 task 下、标 `[未归属请求]`（不丢弃、不硬塞）；
   若该 trace **一条 http 都没有**（老证据 / DSH-only），则不逐条标未归属，
   头行注明"该 trace 无 http 证据，子节点直接挂 task"——没请求可归属不等于每条都掉链；
5. **`step` 的子节点** = 它的 `phase`/`tool`：落库的精确边优先（`parent_span_id` 指向同一
   `call_id` 的 step，**同 bucket** 才认），没有精确边才用"时间包含 + 最内层 step"兜底
   ——0 ms 的 step 是点区间，严格包含会漏掉同刻的子节点；
6. 每个节点打印 `name · kind · status · duration_ms`，缩进表达层级；
7. JSON 节点带嵌套 `children` 与 `path`（`task[0]/http[4]/step[0]/tool[0]`，`[i]` 是该父节点下
   **同 kind 兄弟**的序号）。

**没有任何时间戳时的退化**：整条 trace 都取不到 `start_ns/end_ns`（例如只有 DSH `--json`
事件、没有 session.v4）→ 退化为按 kind 隐式层级 + `parent_span_id` 建树，
`meta.layout="kind_level_fallback"`，不会渲染成空树。

**不丢节点的保证**：`meta.nodes_in_tree` 必须等于 `meta.spans`；若渲染后仍有 span 未进树，
会被兜底挂到根下并标 `[leftover]`，同时列进 `meta.leftovers`（正常应为空）。


---

## 7. `check_obs` 指标口径（分子 / 分母）

| 指标 | 分子 | 分母 | 阈值 |
|---|---|---|---|
| `spans` / `traces` | `obs_spans` 行数 / `distinct trace_id` | — | `>= 200` / `>= 3` |
| `kind[<k>]` | 该 kind 的 span 数 | — | `>= 1`（8 类各一） |
| `write_tool_exact_join_ratio` | `obs_links.join_kind=="exact"` 行数 | **写调用行数**＝`join_kind ∈ {exact, heuristic, unmatched}` 且 `evidence.source != "journal"` 的行数（D4 口径，见 §13） | `== 1.0`；分母 0 → **SKIP**（`--require-links` 时改判 FAIL） |
| `heuristic_join_ratio` | `join_kind=="heuristic"` 行数 | 同上 | `<= 0.05`；分母 0 → **SKIP**（同上） |
| `unmapped_dsh_call_id` | DSH **写**工具调用（`attrs.dsh_side` + 工具名映射为 write）的 `callId` 中，没有被 `join_kind ∈ {exact, heuristic}` 的 link 行作为 `dsh_call_id` 收下的个数 | — | `== 0`；无 DSH 写调用 → **SKIP**（`--require-links` 时改判 FAIL） |
| `invalid_duration_count` | `attrs.invalid_duration=true`，或 `start/end` 均有值且 `end<start` 的 span 数 | — | `== 0` |
| `duplicate_side_effects` | 按 `(trace_id, attrs.idempotency_key)` 对 **tool span** 分组，出现 >1 次且组内无任何 `dedup_hit=true` 的组数 | — | `== 0` |
| `verify_chain[control/review]` | `AuditLog.verify_chain()` / `ReviewAudit.verify_chain()` 的 `ok` | — | `ok=True` |

`readonly` / `not_dsh_origin` 行**不进** join 比例的分母（理由见 §13.4）；网关侧孤儿
`unmatched`（`evidence.source=="journal"`、`reason=no_dsh_event`）也不占分母——它没有对应的
DSH 调用可 join，但仍然落行、仍然列进 gaps。

为便于 grep，`check_obs` 除上述三个指标名外**另打印三行同值别名**：
`join_exact_ratio` / `join_heuristic_ratio` / `join_unmapped`（`evidence="alias of …"`）。

只数 `tool` span 而不含 `step`：journal 的 `step` span 是同一个调用的生命周期记录、
带同一个幂等键，算进去会把"一次调用两条 span"误判成"重复副作用"。
分组带 `trace_id`：不同 run（不同 namespace）会复用同名任务的幂等键，但那是不同执行。

链校验只认**单链**文件（`<run>/runtime/audit.jsonl`、`<run>/runtime/review_audit.jsonl`、
或如 `runs/demo_m1/approval/audit.jsonl` 这类单链根文件）。
合并视图 `audit.ndjson`（control + review 交错，`seq` 各自从 1 开始）**不是**单链，
拿它验链必然在 `seq=1` 断裂——D1 的 `chain_files` 已把这类文件排除。
链文件来源优先级：`--chain-audit/--chain-review` > `<db 目录>/audit.jsonl` >
`<db 目录>/ingest-reports/*.json` 里记录的 `chain_files`。

---

## 8. 已知断链（D1 不修，留给 D2/D4/D5）

> **D4 已修** 第 1 条：`obs_links` 现在由 `resolve_links()` 按
> `(工具名映射, idempotency_key)` 写成 exact 行，`trace_view` 的 tool 节点会显示
> `join=exact(...) dsh=… gw=…`；口径见 §13。第 2/3/4/6 条现状不变。

1. **MCP 不传 DSH callId**（**D4 已修**）：`exec-audit.ndjson` 只有网关侧 `call_id`
   （`chatcmpl-tool-…`），DSH 侧 `callId` 在 MCP 报文里没透传；`mcp-links.ndjson` 里
   `dsh_session_id` / `dsh_call_id` 是**驱动令牌**（`dshtok-…` / `task-0001:r1`），也不是
   真实 UUID / callId。D4 改由 `obs_links` 承载：主键 `(tool, idempotency_key)` 把两侧
   钉在一起，真实 `callId` 从 `events.jsonl` 取、真实 `session_id` 从 `exec-audit.ndjson` 取。
2. **只读工具不产 journal**：`journal.ndjson` 只有写类工具（begin/commit），
   因此只读工具没有 `step` span，对应的 `tool` span 在渲染期直接挂在**包含它的 http** 下
   （没有 http 证据的 run 则直接挂 `task`），不虚构 step。
3. **`TrajectoryRecord` 无 `callId`**：轨迹与审计只能按 `(task_id, step, tool)` 弱关联
   （`obs/trace_tree.py` 的既定结论）。摄取端只在唯一匹配时才补 attrs；
   有歧义就跳过并计入 `sources.trajectory.skipped`，不错配。
4. **`requests.jsonl` 与审计没有 call id**：靠 `request_id` ↔ `revision.created` 精确配对，
   `manual` 版本没有引擎请求，天然配不上。
5. **合并审计视图不能验链**（见 §7）。
6. **DSH `--json` 事件无时间戳**：`dsh-event` 的 tool span `start/end` 为 None，
   要 `session.v4.jsonl` 的 `time` 才能回填；没有 session 就 `duration_ms=null`，
   且因为无区间、渲染期无法被 http 包含 → 归入 task 的 `[未归属请求]` 桶（若该 trace 有 http）。
7. **`http` 的 `task_hint` 可能拿不到**：`HttpRecorder` 按"响应体（NDJSON 取首行）→ query
   string → 路径"逐级提取；仍取不到就落 `tr-<run_id>-unattributed`，并在 report 的
   `unattributed_http` / `unattributed_http_paths`（method+path+request_id 白名单）里列出，
   **不静默**。当前四个 run 实测 `unattributed_http=0`。
8. **`c5-mock-002` 的时间轴本身跨了 ~56 分钟**：该 run 用 `FakeClock(2026-11-27T09:00:00)`
   写审计，而 `requests.jsonl` 用真实墙钟（~09:56），所以其 `task` span 包络
   ≈ 3389169 ms。这是 mock run 的数据性质（两个时钟源），不是摄取错误，也没有被剔除。

---

## 9. 与任务书的差异（均为显式选择，非静默）

1. **journal 的 span key 用 `begin:{task}:{call_id}`**：任务书里 `key=f"{phase}:{task_id}:{call_id}"`
   与映射表"begin+commit 合成 1 条 step span"自相矛盾（phase 进 key 就会拆成两条）。
   实现取映射表语义：同一 `call_id` 的 begin/commit 合并成 1 条 `step` span，key 锚在 `begin`；
   只有 commit 没有 begin 时 key 用 `commit:{task}:{call_id}`，并标 `attrs.begin_missing=true`。
2. **审批单两行（requested/resolved）合并**：key 用 `{chain}:{task_id}:approval:{approval_id}`，
   不再按各自 `seq` 生成两条 span。
3. **`obs_metrics` 加自增主键 `id`**：任务书只列 4 列，SQLAlchemy ORM 需要主键。
4. **`--events` 二义性**：任务书里 `--events` 指 DSH `--json` 事件流，而 `events.ndjson`
   是 SSE 快照。实现按**首行结构**判别（含 `data`+`event` → SSE 快照；否则 → DSH 事件流），
   两者都走 `--events`，不再需要额外开关。
5. **默认报告路径** `<db 目录>/ingest-report.json`（任务书要求），同时**额外**写一份
   `<db 目录>/ingest-reports/<run_id>.json`：多个 run 共用一个库时前一份会被覆盖，
   后一份让 `check_obs` 能列出"每类 span 来自哪个 run"并发现待验的链文件。
6. **`unattributed` trace 名用 `tr-<run_id>-unattributed`**：任务书只给
   `tr-{run_id}-unattributed` 这一种写法，未规定 namespace 参与方式。
7. **`counts.kinds` 固定输出 8 类（含 0）**，便于断言缺哪类，而不是只列出现过的。
8. **`http` span 的 status**：只有 `>= 500` 才算 `error`；`4xx`（如 S1 门禁的 409 是预期行为）
   保持 `ok` 并把状态码放进 `attrs.status`。

---

## 10. D1 实测（`obs/obs.db`，245 spans / 13 traces / 13 task span）

| run | namespace | spans | 各类 span |
|---|---|---|---|
| `runs/e2e/d1-real-001` | （无，默认） | 114 | http 51, llm 5, phase 11, revision 21, step 11, task 4, tool 11 |
| `runs/e2e/c5-real-003` | `c5r3` | 63 | llm 5, phase 11, revision 21, step 11, task 4, tool 11 |
| `runs/e2e/c5-mock-002` | `mock` | 63 | 同上 |
| `runs/demo_m1/approval` | `m1` | 5 | approval 1, phase 1, step 1, task 1, tool 1 |

`runs/e2e/verify-real`（c5-real-003 的副本）**没有**摄进来：245 已超过 `--min-spans 200`，
不需要靠副本凑数。`demo_m1/approval` 是唯一的真实审批单来源（`approval` 类只有 1 条）；
业务 e2e（S1/S2/S3）天然没有审批单，所以 `tr-task-000N` 的 `kinds_missing` 恒含 `approval`——
这是真实缺失，不补假 span。

`check_obs --assert`：8 项断言 + 7 条链校验全部 PASS，6 条 join 指标行
（`write_tool_exact_join_ratio` / `heuristic_join_ratio` / `unmapped_dsh_call_id` 三个主指标
＋ 三个 `join_*` 别名）按设计 SKIP（D1 库里没有 `obs_links`、没有 DSH 证据）——
`--require-links` 会把这 6 行改判 FAIL。D4 的真证据库 `obs/obs-dsh.db` 是全 PASS（见 §13.7）。

`tr-task-0001`（d1-real-001）：35 spans（http 16 / task 1 / step 3 / phase 3 / tool 3 /
llm 2 / revision 7），**一棵树**：`task-0001` 下 16 条 http，每条 http 下挂被它包含的
`step →（decide / tool）`、`llm`、`revision`；`nodes_in_tree=35`（不丢节点）、
未归属请求 0 条、`kinds_missing=['approval']`。其余三条 trace 在各自 run 内
（`tr-c5r3-task-000N` / `tr-mock-task-000N` / `tr-m1-task-0001`）同样是一棵树。

---

## 11. 复跑

```powershell
python obs\ingest.py --run-dir runs\e2e\c5-real-003 --db obs\obs.db --namespace c5r3
python obs\ingest.py --run-dir runs\e2e\c5-mock-002 --db obs\obs.db --namespace mock
python obs\ingest.py --run-dir runs\demo_m1\approval --db obs\obs.db --namespace m1 --run-id demo_m1-approval
# e2e 默认 engine=dsh；直连真引擎是 dev-only 对照，必须显式 --dev-real
python scenarios\e2e\run_e2e.py --engine dsh --run-id d1-dsh-001
python scenarios\e2e\run_e2e.py --engine real --dev-real --run-id d1-real-001
python obs\ingest.py --run-dir runs\e2e\d1-real-001 --db obs\obs.db
python scripts\check_obs.py --db obs\obs.db --assert
python obs\trace_view.py --db obs\obs.db --trace-id tr-task-0001 --format md
```

重建前先删 `obs\obs.db*`、`obs\ingest-report.json`、`obs\ingest-reports\`、`runs\e2e\d1-real-001\`
（`run_e2e.py` 遇到已存在的 run 目录会 exit 2）。

单文件用法（不用 `--run-dir` 时逐项给）：

```powershell
python obs\ingest.py --audit <audit.jsonl> --review-audit <review_audit.jsonl> `
  --trajectory <trajectory.ndjson> --requests <requests.jsonl> --journal <journal.ndjson> `
  --events <events.ndjson|dsh/.../events.jsonl> --session <dsh/.../session.v4.jsonl> `
  --http <http.ndjson> --db obs\obs.db --namespace <ns> --run-id <id>
```

其它开关：`--report <path>`、`--rebuild-spans`（先清空 `obs_spans` 再重建）、
`check_obs --json / --require-links / --chain-audit / --chain-review`、
`trace_view --format json --out <file>`。

---

## 12. 三条红线告警与观测 API（D5）

D5 把"这个 run 有没有出红线"做成**确定性**的三条告警，由 `obs/alerts.py::evaluate()`
统一算、由 `obs/api.py` 的只读 router 暴露给 `web/timeline.html`。
三条红线**不复用 Pacer 的计数器口径**，只认 `obs_spans` / 两条审计链 / DSH run 元数据。

### 12.1 三条红线的定义（实现口径）

| 红线 | 命中条件 | `value` | `threshold` |
|---|---|---|---|
| `duplicate_side_effects` | `obs_spans` 中 `kind=="tool"` 且有 `attrs.idempotency_key`，按 **`(trace_id, 幂等键)`** 分组：同组出现 >1 次且组内**没有任何一次** `attrs.dedup_hit is true` → 计 1 条 | 命中组数（每 (trace_id, 键) 计 1） | `== 0` |
| `verify_chain` | `control` / `review` 两条链分别 `verify_chain()`，任一返回 `(False, seq)` → 该链 FAIL | 失败链数 | `0 broken` |
| `forward_stalls` | **DSH run 级**：`run_dir/dsh/*/meta.json` 的 `exit_code != 0` 或 `timed_out` 或事件流里没有 `final` 事件 → 计 1 次前向停滞 | 命中 run 数 | `== 0` |

**为什么 `duplicate_side_effects` 的分组带 `trace_id`**（与 §7 的 `check_obs` 同口径）：

- 只数 `tool` 不含 `step`：journal 的 `step` span 是**同一次调用**的生命周期记录、带同一个
  幂等键，算进去会把"一次调用两条 span"误判成重复副作用；
- 带 `trace_id`：不同 run（不同 namespace）会**复用同名任务**的幂等键，但那是不同执行。
  当前 `obs/obs.db` 实测 12 个幂等键里有 11 个被 `tr-task-000N` / `tr-c5r3-task-000N` /
  `tr-mock-task-000N` 三个 run 各写一次；按**裸键**分组会把 11 组跨 run 复用误报成重复副作用。
- 这些跨 trace 复用的键不被计数，但会列在 `evidence.cross_trace_keys` 里（**可见、不静默**），
  便于人判断是"同一 trace 内真的重复了"还是"不同 run 复用同一个键"。

**`verify_chain` 的链路径优先级**（每条链各自解析）：

1. 显式参数 `control_audit` / `review_audit`；
2. `report_path`（`obs/ingest-report.json`）的 `chains.<name>`，缺失时退回 `chain_files.<name>[0]`；
3. `run_dir/runtime/audit.jsonl`（control）/ `run_dir/runtime/review_audit.jsonl`（review）。

`verify_chain` 用 `AuditLog.__new__` / `ReviewAudit.__new__` 的**裸实例**只读调用，
不构造、不建目录、不写文件。**缺链文件 → SKIP**（`evidence.chains[].skipped="no chain file"`、
`evidence.skipped_chains` 非空、`evidence.note` 写明），`ok=true` 但**不等于验证通过**。

**`forward_stalls` 的事件流定位**：`meta.json` 里 `events_path / events / transcript_path / …`
显式指向 > 同目录 `events.jsonl`（`obs/ingest.py` 的目录约定是 `<run>/dsh/<label>/events.jsonl`，
`<label>` 是**会话标签**如 `S2-initial-01`；业务 task 取 `meta.json.business_task_id`，见 §13.8）
> 同目录 `*event*.jsonl`。`final` 事件按 `type / event / kind / name ∈ {final, final_answer, final_event}`
（或 `final: true`）识别——DSH `--json` 的事件类型里 `final` 就是最终回答（见 `obs/ingest.py`
的 `text / final / 其它` 分支）。读不到事件流 → `reasons=["no_event_stream"]`，**按 FAIL 计**
（无法证明有 final，就不能当成"前向没停滞"）；`meta.json` 本身读不出来 → `reasons=["meta_unreadable"]`，
同样计 1 次。

**`run_dir` 未提供时 `forward_stalls` 记 SKIP**：

```json
{"name": "forward_stalls", "ok": true, "value": 0, "threshold": "== 0",
 "evidence": {"skipped": "no run_dir",
              "note": "SKIP 不等于 PASS：未提供 run_dir，DSH run 级前向停滞本次没有检查。"}}
```

`value=0` 是因为**没有命中**，不是因为**检查过且通过**；web banner 会把
`evidence.skipped` 非空的项单列为 SKIP（黄色），不会混进"三条红线全绿"（绿色）。
`run_dir` 存在但没有 `dsh/*/meta.json`（D3 产物缺失）同样记 SKIP 并写明原因。

### 12.2 `obs/api.py`（只读 router）

```python
from obs.api import make_router
app.include_router(make_router("obs/obs.db", run_dir="runs/e2e/d1-real-001",
                               report_path="obs/ingest-report.json"))
```

| 方法 | 路径 | 返回 |
|---|---|---|
| GET | `/obs/traces?limit=&task_id=` | `{"traces":[{"trace_id","spans","kinds","start_ns","end_ns","duration_ms","task_id"}], "count":n, "total":m}` |
| GET | `/obs/traces/{trace_id}` | `{"trace_id","tree","meta"}`；不存在 → 404 `{"error":{"code":"trace_not_found","message":…}}` |
| GET | `/obs/alerts?run_dir=` | `obs.alerts.evaluate(...)` 的结果（`run_dir` 覆盖启动时的默认值） |

- `db_path` 不存在 → `make_router` 直接抛 `FileNotFoundError`（启动即报错，不静默 200 空树）；
- 建树**直接调用** `obs.trace_view.build_view()`——同一套 `time_containment` 七层树，
  没有第二份建树逻辑，也没有改 `trace_view.py` 的一行（CLI 输出逐字节不变）；
- `tree` 是根节点（带嵌套 `children`）；多根布局（`layout="kind_level_fallback"` 且 http/task
  各自成根）用一个 `_synthetic_root=true` 的包装节点包住全部根，保证**不丢节点**，
  同时 `meta.synthetic_root=true` 说明这层包装不是 span；
- `count` 是本次返回条数，`total` 是过滤后的总数（`limit` 截断前）；
- 只读：没有写端点，不碰 `api/**`、不改 `api/openapi.json`（这个 router 不进 `api` 包）。

### 12.3 web（`scripts/web_server.py --obs-db`）

```powershell
python scripts\web_server.py --port 3082 --obs-db obs\obs.db `
  --obs-run-dir runs\e2e\d1-real-001 --obs-report obs\ingest-report.json
# 打开 http://127.0.0.1:3082/timeline
```

- 给 `--obs-db` 才 `include_router(make_router(...))` 并把 `/timeline` 指到 `web/timeline.html`；
  **不给时与之前逐字段一致**（不新增任何路由、日志行不变）；
- 页面 `web/timeline.html` + `web/app.js`：左侧列 trace（task_id / spans / 总耗时），
  右侧渲染 `GET /obs/traces/{id}` 的七层树（缩进 + `name · kind · status · duration_ms`，
  `llm` / `approval` / `revision` 不同颜色），顶部 banner 显示三条红线
  （全绿 / FAIL 红条带 `name/value/evidence` / SKIP 黄条）；纯静态 + `fetch`，无第三方库。

### 12.4 复跑

```powershell
python -m pytest tests\test_obs_alerts.py -q
python obs\alerts.py --db obs\obs.db --report obs\ingest-report.json `
  --run-dir runs\e2e\d1-real-001 --json
```

---

## 13. join 规则与 `obs_links`（D4）

目标：**跨 DSH 的树不再断在 `tc-xxxx`**。一轮 DSH 业务调用的证据分散在四处
（`mcp-links.ndjson` / DSH `events.jsonl` / 网关 `journal.ndjson` / L1 `exec-audit.ndjson`），
D4 的 `Ingestor.resolve_links()` 把它们裁决成 `obs_links` 的一行，
`(trace_id, gateway_call_id)` 是主键，重复 upsert **合并 evidence 不报错**。

### 13.1 三种来源各自能证明什么（实测）

| 来源 | 里面有的键 | 里面**没有**的 |
|---|---|---|
| `mcp-links.ndjson`（MCP 业务服务器写工具后落行） | `tool`（网关名）、`idempotency_key`、`args_digest`、`http_request_id`、驱动令牌 `dsh_session_id`/`dsh_call_id`、`join_kind`（`_dsh` 是否齐全） | 网关 `call_id`（`tc-xxxx`）、真实 DSH UUID / callId |
| DSH `events.jsonl` 的 `tool_call` / `tool_result` | 真实 `callId`（`chatcmpl-tool-…`）、`tool`（`mcp__business__<python名>`）、入参里的 `_dsh{session_id, call_id}`、`result`（JSON 字符串，写工具里有 `idempotency_key`） | 时间戳（`--json` 没有）、网关 `call_id` |
| 网关 `journal.ndjson`（begin/commit） | `payload.call_id`（`tc-xxxx`）、`payload.tool`（网关名）、`payload.idempotency_key`、`payload.args_digest`、`payload.trace_id`、`payload.session_id`（`sess-task-0001`） | 任何 DSH 侧标识 |
| L1 `exec-audit.ndjson` | 真实 `session_id`（`session-<uuid>`）、真实 `call_id`、`tool`（`mcp__business__<python名>`） | `idempotency_key`、网关 `call_id` |

结论：**只有 `idempotency_key` 是两侧逐字相同的键**（`task-0001:1` / `task-0001:1:submit` / `task-0001:2` …）。
`_dsh` 令牌只把"驱动方那一步"和"真实 callId"绑起来，它和 journal 之间没有任何共享字段。

### 13.2 逐级裁决顺序（只认能证明的）

| 级 | 条件 | `join_kind` | `join_method` |
|---|---|---|---|
| 1 | `(工具名映射, idempotency_key)` 命中 journal 的 begin 行 | `exact` | `idempotency_key` |
| 2 | 写工具入参带完整 `_dsh{session_id, call_id}` 且**叠加工具名映射**唯一命中一次 DSH 调用，同时第 1 级也成立 | `exact` | `dsh_param+idempotency_key` |
| 2' | 只有第 2 级（令牌绑到了真实 callId）但 journal 侧配不上 | `unmatched` | `null`（`reason` 见 13.5） |
| 3 | 只剩 `(trace_id 或 task_id)` + 工具名映射 + `|t_dsh - t_gateway| <= 2s` | `heuristic` | `time_window` |
| 4 | 以上都不成立 | `unmatched` | `null` |
| 5 | 只读业务工具 | `readonly` | `null`（**不写 links 行**，只计数） |
| 6 | 网关有写、但该工具没有 DSH 来源（`scenario.write_artifact`） | `not_dsh_origin` | `null` |

- **`args_digest` 以 journal 为准**：MCP 侧 `args_digest` 是对"业务入参（去掉 `_` 前缀键）"
  算的，网关侧是对"网关收到的完整 args"算的，实测两者**不一致**（`tc-0001` 就是）。
  所以 `obs_links.args_digest` 取 journal 的，MCP 侧那份放
  `evidence.link_args_digest` 并置 `evidence.args_digest_mismatch=true`，**不拿它当 join 依据**。
- `trace_id` 取 journal 的 `payload.trace_id`（缺失时由 `task_id` 推 `tr-`+task）；
  `gateway_call_id` 取 journal 的 `payload.call_id`。
- **顺序不可回退**：第 1 级命中就不再看时间窗；第 3 级只在第 1 级**完全没命中**时启用，
  因此 heuristic 永远带 `join_method="time_window"`，不会被记成 exact。
- 时间窗用**带符号**的 `Δt`（`evidence.delta_ms` 可负），**不取绝对值来伪造顺序**；
  `|Δt|` 相等且 >1 个候选 → `ambiguous`，不猜。

### 13.3 工具名映射表（写死在 `obs/ingest.py:TOOL_MAP`）

```
mcp__business__biz_read_context    -> biz.read_context      readonly
mcp__business__biz_draft_validate  -> biz.draft.validate    readonly
mcp__business__biz_task_status     -> biz.task.status       readonly
mcp__business__biz_draft_write     -> biz.draft.write       write
mcp__business__biz_draft_submit    -> biz.draft.submit      write
mcp__business__biz_revision_revise -> biz.revision.revise   write
biz.read_context / biz.draft.validate / biz.task.status        （网关名原样，readonly）
biz.draft.write / biz.draft.submit / biz.revision.revise       （网关名原样，write）
```

**没有映射就不猜**：`mcp__business__biz_unknown` 之类一律 `join_kind="unmatched"` +
`evidence.reason="tool_map_missing"`，并进 gaps。

### 13.4 比例的分子/分母（`check_obs` 与 `report.links` 同一口径）

| 量 | 定义 |
|---|---|
| 分母 `denominator` | DSH 侧写调用数 ＝ `exact + heuristic + DSH 侧 unmatched` 的行数 |
| `exact_ratio` | `exact` / 分母 |
| `heuristic_ratio` | `heuristic` / 分母 |
| `unmapped_dsh_call_id` | DSH 写调用 `callId` 里，没有被 `exact`/`heuristic` 行收下的个数 |

- **`readonly` 不进分母**：只读工具不产 journal（§8 第 2 条），天生没有可 join 的网关调用；
  把它们算进分母只会稀释比例。实测 `d3-verify-lead` 有 15 个只读调用（4 read_context +
  8 draft_validate + 3 task_status），全部 `join_kind="readonly"`，且**不写 `obs_links` 行**。
- **`not_dsh_origin` 不进分母**：`scenario.write_artifact`（`final.md` 落盘）由场景代码在
  DSH 之外调用，没有 DSH 来源；它是"本来就不该有 DSH 侧"，不是断链。落行便于计数。
- **网关侧孤儿 `unmatched`（`evidence.source=="journal"`，`reason="no_dsh_event"`）不占分母**：
  一次未证明的调用会在 DSH 侧和网关侧各留一行（`source` 区分），分母只数 DSH 侧，
  避免同一次调用被算两次；两侧都落行、都进 gaps，不合并。
- 分母 0 → `check_obs` 记 **SKIP**（`--require-links` 时改判 FAIL）；
  `--require-links` 下三项都是硬断言：分母 > 0、`exact_ratio == 1.0`、
  `heuristic_ratio <= 0.05`、`unmapped_dsh_call_id == 0`。
- `ingest --require-links` 用同一个判据（`link_problems()`），任一不满足 → exit 1。

### 13.5 `unmatched` 的 `evidence.reason` 闭集

| `reason` | 含义 |
|---|---|
| `no_journal_row` | DSH 侧有调用（或 link 行），journal 里没有对应写调用 |
| `no_dsh_event` | 网关有写调用，DSH 侧完全没有这次调用 |
| `ambiguous` | 候选 >1 且无法唯一裁决（同幂等键多行 / 时间窗并列最小） |
| `tool_map_missing` | 工具名不在映射表里（不猜） |

### 13.6 `dsh_call_id` / `dsh_session_id` 的填法

- `dsh_call_id` ＝ DSH 的**真实** `callId`（`events.jsonl` 的 `callId`，与 `exec-audit` 的
  `call_id` 逐字相同——这条配对是精确的，也是 §13.1 里唯一能拿到真实 UUID 的通道）。
  link 行里的驱动令牌（`task-0001:r1`）**只**用来说明"这一步是哪一步"，**不写进** `dsh_call_id`。
- `dsh_session_id` 优先级：`exec-audit` 的 `session_id`（UUID）> `events.jsonl` 的
  `sessionId` / `meta.json` 的 `session_id` > link 行的驱动令牌。
  用令牌兜底时 `evidence.dsh_session_source="driver_token"`，其余为 `exec_audit` / `dsh_events`。
- `evidence.dsh_param`：`verified`（令牌在 DSH 入参里找到且工具名一致）/ `present`
  （link 行有令牌但 DSH 侧找不到）/ `unpaired`（link 行没令牌）。

### 13.7 实测（`runs/e2e/d3-verify-lead` + `runs/e2e/d3-dsh-001`，写入 `obs/obs-dsh.db`）

真实证据逐字（节选，长度受限处用 `…`）：

`mcp-links.ndjson`（驱动令牌是"令牌"，不是 UUID）：

```json
{"ts": "2026-11-27T05:18:36.728237+00:00", "tool": "biz.draft.write", "idempotency_key": "task-0001:1",
 "args_digest": "sha256:64a450689f30…", "http_request_id": "req-4c46e9f99905", "http_status": 200,
 "dsh_session_id": "dshtok-d3-verify-lead-S2-initial-1", "dsh_call_id": "task-0001:r1", "join_kind": "exact"}
```

`runtime/journal.ndjson`（begin；节选与 join 有关的字段）：

```json
{"created_at": "2026-11-27T13:18:36.634485", "phase": "begin", "step": 1, "task_id": "task-0001",
 "payload": {"…": "…", "args_digest": "sha256:e80eebe658d8…", "call_id": "tc-0001",
             "idempotency_key": "task-0001:1", "session_id": "sess-task-0001",
             "tool": "biz.draft.write", "trace_id": "tr-task-0001"}}
```

`dsh/S2-initial-01/events.jsonl`（`result` 是 JSON **字符串**，写工具里有 `idempotency_key`）：

```json
{"type":"tool_result","callId":"chatcmpl-tool-b2049583977faf7e","status":"completed",
 "result":"{\"args_digest\":\"sha256:64a450689f30…\",\"artifact\":{…},\"idempotency_key\":\"task-0001:1\",…}"}
```

`exec-audit.ndjson`（唯一同时给出真实 UUID + 真实 callId 的来源）：

```json
{"ts":"2026-11-27T05:18:33.714Z","session_id":"session-fca8ee83-32e3-44aa-87d7-ef1093574bf3",
 "tool":"mcp__business__biz_read_context","call_id":"chatcmpl-tool-985705613aa5b236","verdict":"allow",…}
```

裁决结果（`obs/obs-dsh.db` 的 `obs_links` 一行，`resolve_links()` 产出）：

```json
{"trace_id": "tr-task-0001", "gateway_call_id": "tc-0001",
 "dsh_session_id": "session-fca8ee83-32e3-44aa-87d7-ef1093574bf3",
 "dsh_call_id": "chatcmpl-tool-b2049583977faf7e",
 "args_digest": "sha256:e80eebe658d8dc142790ffdbf94551f84c368da5a7d5c91d67adc795d9f20ba0",
 "join_kind": "exact", "join_method": "dsh_param+idempotency_key",
 "evidence": {"args_digest_mismatch": true, "delta_ms": 93.752, "dsh_param": "verified",
              "dsh_session_source": "exec_audit", "idempotency_key": "task-0001:1",
              "join_methods": ["dsh_param", "idempotency_key"], "link_args_digest": "sha256:64a450689f30…",
              "journal_args_digest": "sha256:e80eebe658d8…", "…": "…"}}
```

| run | 写调用 | exact | heuristic | unmatched | readonly | not_dsh_origin | `exact_ratio` | `unmapped_dsh_call_id` |
|---|---|---|---|---|---|---|---|---|
| `d3-verify-lead` | 14 | 14 | 0 | 0 | 15 | 6 | 1.0 | 0 |
| `d3-dsh-001`（ns `d3a`） | 14 | 14 | 0 | 0 | 14 | 6 | 1.0 | 0 |

`trace_view` 的 tool 节点两侧都带同一行 join（网关 `tc-xxxx` 侧 + DSH `chatcmpl-tool-…` 侧）：

```
- `mcp__business__biz_draft_write` · tool · ok · 915.0 ms  join=exact(dsh_param+idempotency_key) dsh=chatcmpl-tool-b2049583977faf7e gw=tc-0001
  - `biz.draft.write` · tool · ok · 62.0 ms  join=exact(dsh_param+idempotency_key) dsh=chatcmpl-tool-b2049583977faf7e gw=tc-0001
```

### 13.8 跨 DSH 的树：DSH 会话落到业务 task

`mcp-links` 里没有业务 `task_id`，但 `dsh/<label>/meta.json` 有 `business_task_id`
（D3 写下的确定性事实）。`obs/ingest.py` 的 `_resolve_dsh_task()` 优先用它，读不到才退回
目录名（D1 口径），并把归属来源记进 `report.dsh_task_attribution`：

```json
{"S2-initial-01": {"task_id": "task-0001", "source": "meta.json:business_task_id",
                   "session_id": "session-fca8ee83-…", "scenario": "S2", "stage": "initial"}}
```

于是 `dsh/S2-initial-01/events.jsonl` 与 `dsh/S2-revise-02/events.jsonl` 的 span 都挂到
`tr-task-0001`（同一 task 的多个会话用 `key=f"{session_label}:{seq}"` 区分，不会互相覆盖）。
`exec-audit` 的行没有 `task_id`，按 `call_id` → DSH 调用 → 业务 task 归属（逐字相等，精确）。

**注意**：早于 D4 的旧库里 DSH span 在 `tr-<session_label>` 下；改成新口径后请**写入新库**
（或 `--rebuild-spans` + 新库），否则同一个库会同时留着两套 trace。

### 13.9 复跑

```powershell
python -m pytest tests\test_obs_join.py -q
python obs\ingest.py --run-dir runs\e2e\d3-verify-lead --db obs\obs-dsh.db --require-links
python obs\ingest.py --run-dir runs\e2e\d3-dsh-001 --db obs\obs-dsh.db --namespace d3a --require-links
python scripts\check_obs.py --db obs\obs-dsh.db --assert --require-links
python obs\trace_view.py --db obs\obs-dsh.db --trace-id tr-task-0001 --format md
```

### 13.10 已知边界（不掩盖）

1. **L2 未真正裁决**：`d3-verify-lead` 的 `approval-audit.ndjson` 7 行**全是
   `plugin-mounted`**，没有一行 `resolution/approval_id` 裁决记录。`kind[approval]` 能过
   （7 个 span 落在 `tr-d3-verify-lead-unattributed`），但属性里 `resolution=null`——
   这是"L2 插件挂了、没真裁决"，不是"审批通过"。
2. **`_dsh` 令牌不能单独落到 journal**：网关 `journal.payload` 不记驱动令牌，
   所以"只有 `_dsh`、没有 `idempotency_key`"的调用只能记 `unmatched`（`no_journal_row`）。
   这是设计的诚实边界，不是漏实现——`_dsh` 只负责把 link 行绑到真实 `callId`。
3. **一个 task 的多次会话共用同一步令牌**：`_dsh` 必须叠加工具名映射才能唯一；
   同一步里同名工具被调用两次时仍会 `ambiguous`（不猜）。
4. **`scenario.write_artifact` 与 DSH 无关**：`not_dsh_origin` 只是不让它污染分母，
   不代表它被 join 过。

