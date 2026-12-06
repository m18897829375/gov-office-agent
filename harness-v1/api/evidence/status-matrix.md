# M6-a API 状态码矩阵（TestClient 实跑，非示意）

| 请求 | 状态码 | code |
|---|---:|---|
| GET /v1/healthz | 200 | - |
| GET /v1/models (no auth) | 401 | unauthenticated |
| GET /v1/models | 200 | - |
| POST /v1/tasks (no idem) | 400 | invalid_request |
| POST /v1/tasks | 201 | - |
| POST /v1/tasks (replay) | 200 | - |
| POST /v1/tasks (conflict) | 409 | idempotency_conflict |
| GET /v1/tasks/{id} | 200 | - |
| POST tool-calls allow | 200 | - |
| POST tool-calls schema | 422 | schema_invalid |
| POST tool-calls 403 policy | 403 | policy_denied |
| POST tool-calls 404 tool | 404 | not_found |
| GET trajectory | 200 | - |
| GET audit export | 200 | - |
| POST resume | 200 | - |
| POST tool-calls 202 | 202 | - |
| GET task pending | 200 | - |
| POST decide (wrong role) | 403 | policy_denied |
| POST decide approve | 200 | - |
| POST decide again | 409 | state_conflict |
| POST tool-calls 429 | 429 | budget_exhausted |

## 错误体示例（401）
{"error": {"code": "unauthenticated", "message": "missing bearer token", "request_id": "req-fd2ecf16d3c8"}}

## 202 示例（审批待决）
{"status": "pending_approval", "approval_id": "ap-0001", "tool_call_id": "tc-0003", "task_id": "task-0002", "required_role": "reviewer", "matched_rule": "approve-write-record"}
## 403 示例（policy_denied）
{"error": {"code": "policy_denied", "message": "no_matching_rule", "request_id": "req-d8c9ad800b44", "details": {"matched_rule": "default", "reason": "default:no_matching_rule"}}}

## 409 示例（审批通过但 verify 失败 → blocked）
{"error": {"code": "state_conflict", "message": "verify_failed:receipt_mismatch", "request_id": "req-cf4d21741146", "details": {"blocked": true, "reason": "verify_failed:receipt_mismatch", "tool_call_id": "tc-0003"}}}

---

# M6-b 新增端点矩阵（TestClient 实跑）

| 请求 | 状态码 | code |
|---|---:|---|
| GET /v1/approvals?status=pending（reviewer） | 200 | - |
| GET /v1/approvals（clerk） | 403 | policy_denied |
| GET /v1/approvals?status=bogus | 400 | invalid_request |
| GET /v1/approvals?limit=0 / 101 / offset=-1 | 400 | invalid_request |
| POST /v1/tasks/{id}/cancel（有 pending） | 200 | -（`cancelled=1`） |
| POST /v1/tasks/{id}/cancel（重复） | 200 | -（`cancelled=0`，幂等） |
| POST /v1/tasks/{id}/cancel（已执行） | 409 | state_conflict |
| POST /v1/tasks/{id}/cancel（未知任务） | 404 | not_found |
| GET /v1/tasks/{id}/events | 200 | `text/event-stream` |
| GET /v1/tasks/{id}/events（Last-Event-ID 非法） | 400 | invalid_request |
| GET /v1/tasks/{id}/events（未知任务） | 404 | not_found |

## 一调用一行（M6-b 收口实证）

```
202:        rows=1  tc-0001 pending      decision.made=require_approval   approval=ap-0001
approve:    rows=1  tc-0001 committed    trajectory=1
decision.made reasons = ["rule:approve-write-record", "pre_approved:rule:approve-write-record"]
approval.requested count = 1   （不再产生第二张审批单）
```

## SSE 首帧样例（任务：一次待批准写调用）

```
id: 1
event: approval.requested
data: {"fields": {"approval_id": "ap-0001", "required_role": "reviewer", ...}, "kind": "approval.requested", "seq": 1, ...}

...
event: end
data: {}
```
