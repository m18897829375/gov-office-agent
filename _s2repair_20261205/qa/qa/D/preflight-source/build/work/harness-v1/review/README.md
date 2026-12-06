# review — 人审 / 回退领域包（C2）

> 把"起草 → 提交 → 审核（批准/驳回）→ 修订/回退 → 定稿"落成**可单测、可持久化、可审计**的领域层。
> 本包不依赖 FastAPI，也不依赖场景生成；HTTP 端点在 `api/scenarios.py`（C3），
> UI 在 `web/`（C4），三场景生成与 e2e 在 `scenarios/`（C5）。

## 1. 状态机

```text
draft ──submit──▶ pending_review ──approve──▶ approved ──finalize──▶ final
                       │  │
                       │  └──timeout(SLA, 默认 24h)──▶ expired ──resubmit──▶ pending_review
                       └──reject(reason_code)──▶ rejected ──revise──▶ draft(revision+1)

v0 扩展（已写进 PRD/README）：
  draft ──revise──▶ draft(revision+1)
  draft / rejected ──restore──▶ draft(revision+1)   # 回退到更早 revision
  final ──revise──▶ draft(revision+1)               # 新周期；旧 final 只读
  final ──finalize──▶ final                          # 幂等
```

`review/state.py` 的 `TRANSITIONS` 是唯一事实源；未列出的组合抛 `IllegalTransition`，
service 在抛之前落 `review.invalid_transition` 审计。

| 当前 | 动作 | 新状态 | 约束 |
|---|---|---|---|
| draft | submit | pending_review | 仅创建人；必须有 revision；记 due_at |
| draft | revise | draft(rev+1) | 仅创建人 |
| draft | restore | draft(rev+1) | 目标 revision 必须更早 |
| pending_review | approve | approved | 审核人 ≠ 提交人（按 user_id） |
| pending_review | reject | rejected | `reason_code` 必填，固定枚举 |
| pending_review | timeout | expired | `now > due_at`，系统扫描 |
| rejected | revise | draft(rev+1) | parent = 被驳回版 |
| rejected | restore | draft(rev+1) | 目标 revision 必须更早 |
| expired | resubmit | pending_review | 同一 revision；新 due_at |
| approved | finalize | final | 记 final_revision + 产物 |
| final | finalize | final | 幂等，返回同一 final |
| final | revise | draft(rev+1) | 新周期；旧 final 快照保留 |

## 2. 角色分离

- **起草人 `clerk`**：创建/提交/修订/回退/定稿**自己的**任务；不能审批。
- **审核人 `reviewer`**：查看本租户全部任务、批准/驳回；不能改正文；不能审批自己提交的任务。
- **管理员 `admin`**：同审核人；可查看全部；不能绕过状态机；同样不能自审。

自审判定按 **`user_id`**，不按角色：`review.reviews.submitter_id == decider.user_id` 时
落 `review.denied_self_review` 并抛 `SelfReviewDenied`，任务保持 `pending_review`。

## 3. SLA

- 默认 `24h`（`DEFAULT_SLA_HOURS`；可用 `GOV_REVIEW_SLA_HOURS` 或任务级 `sla_hours` 覆盖，范围 `(0, 720]`）；
- 提交时写 `due_at = now + sla`；`sweep_expired()` 在每次读取/决定前扫描
  `state=pending_review AND due_at <= now`，CAS 成功才置 `expired` 并落 `review.expired`；
- `expired` 只能 `resubmit`（同一 revision，新 due_at），不能直接批准；
- 已 `expired` 的审批单不会复活；重复扫描幂等（第二次返回空）。

## 4. 幂等与并发

- **创建/提交/重提**：service 用条件 UPDATE（CAS）从 `draft`/`expired` 推进；失败抛 `StateConflict`；
- **批准幂等**：同一 `review_id` + 同一审核人 + 同一 revision 重复 `approve` → 返回
  `idempotent_replay=true`，**不再**产生 `review.decided` / 轨迹 / 第二份 final；
- **两人同时审批**：CAS 只有一个赢家；后到者 409 `StateConflict`，落 `review.conflict`；
- **finalize 幂等**：同一任务重复 `finalize` 返回同一 `final_revision`，不写第二份；
- **修订/回退**：revision 插入与 task 推进在**同一事务**（`insert_revision_and_update_task`），
  避免"有版本、无 head"的中间态；revision 唯一约束兜底并发。

已知边界：DB 事务与**文件审计/轨迹**不在同一事务——CAS 提交后、审计追加前崩溃会出现
"状态已变、审计未落"的窄窗口。与 gov 控制面（`04 §2`）的写入顺序一致，已登记不隐瞒。

## 5. 审计与轨迹

**独立审计链**（原因：`gov_harness.models.AuditKind` 是 `src` 的闭集，本项目不改 `src`）：
`review/audit.py` 复用 `gov_harness.models.audit_hash` 的同一算法，写 `review_audit.jsonl`；
`evidence/audit.ndjson` 合并展示时按 `chain` 区分，两条链**分别** `verify_chain`。

事件（11 类）：

| kind | 关键字段 |
|---|---|
| `review.submitted` | review_id, revision, submitter_id, submitter_role, due_at, previous_state |
| `review.resubmitted` | review_id, previous_review_id, revision, submitter_id, due_at |
| `review.decided` | review_id, revision, decision, reviewer_id, reviewer_role, reason_code, reason_text, decided_at |
| `review.denied_self_review` | review_id, revision, submitter_id, actor_id |
| `review.conflict` | review_id, revision, actor_id, current_state, existing_action/existing_reviewer_id |
| `review.expired` | review_id, revision, due_at, expired_at |
| `review.gate_blocked` | review_id, revision, actor_id, gate, reason, details |
| `review.invalid_transition` | action, state, actor_id, revision |
| `revision.created` | revision, parent_revision, source, content_digest, actor_id, validation_ok, request_id |
| `revision.restored` | from_revision, to_revision, source_revision, actor_id, content_digest |
| `task.finalized` | revision, content_digest, actor_id, artifact_path, artifact_digest |

**轨迹**写进既有 `rt.trajectory`：`kind="review"`（提交/决定/超时/定稿）与
`kind="revision"`（建版/回退）；`tool` 为 `review.*` / `revision.*`；`review` 字段带
`review_id/decision/reason_code`；`step` 从 1000 起，避免污染工具步数。
工具调用轨迹仍由网关独占（`kind="tool_call"`），**一调用一行**不受影响。

## 6. 持久化（SQLAlchemy 2.0 / SQLite WAL）

`review/store.py`，DB 默认 `<run_root>/review.db`（独立于 gov 的 `state.db`）：

- `review_tasks`：`id, tenant_id, scenario_key, scenario, title, state, current_revision,
  final_revision, final_artifact_path/digest, created_by, created_role, trace_id,
  session_id, input_json, sla_hours, due_at, submitted_at, validation_json,
  prompt_version/fingerprint, policy_fingerprint, created_at, updated_at`；
- `revisions`：`id, task_id, revision, parent_revision, restored_from, source, content,
  content_digest, output_json, validation_json, artifact_path/digest, request_id,
  created_by, created_at`，`UNIQUE(task_id, revision)`；
- `reviews`：`id, task_id, revision, action, state_before, state_after, submitter_id/role,
  reviewer_id/role, reason_code, reason_text, decided_at, due_at, created_at`。

`busy_timeout=5000` + WAL；CAS 用 `UPDATE ... WHERE state=?` 的 rowcount 判定。

## 7. 使用（测试与后续 API）

```python
from gov_harness.cli import build_runtime
from review import ReviewService, REASON_CODES

rt = build_runtime("runs/demo")
svc = ReviewService.from_runtime(rt, sla_hours=24)
view = svc.create_task(task_id="task-0001", scenario_key="S2", scenario="doc_draft",
                       title="…", input_data={...}, actor=clerk_subject)
svc.add_revision("task-0001", content="…", actor=clerk_subject, validation={"ok": True})
svc.submit("task-0001", clerk_subject)
svc.decide(view["pending_review"]["id"], reviewer_subject,
           decision="reject", reason_code="要素缺失", reason_text="缺主送")
```

验收：

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1
python -m pytest tests/test_review_flow.py -q
# 期望：全绿；非法迁移/自审/并发/幂等/SLA/审计篡改均有断言
```

## 8. 明确不做

- 不做自动批准/自动定稿；不把 LLM 当审批人；
- 不做多级会签/加签（v0 单人审核）；
- 不做 HMAC 审计签名（gov 链的 M1 口径；本链同样只做哈希链）；
- 不做 Postgres 迁移（复用 D1 的 SQLite/WAL；换 URL 即可）；
- 不写 `src/gov_harness/**`；不把 `review.*` 事件混进 gov 审计链；
- 不做跨租户/跨任务批量审批。
