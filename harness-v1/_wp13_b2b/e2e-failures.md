# B2B e2e 失败证据（逐字抽取，不转述）

只摘失败那次会话的 DSH stderr 首行错误与断言详情；完整文件在各 run 目录。

## b2b-e2e-01::S1-revise-06（exit_code=1）

```text
dsh: MALFORMED_RESPONSE: Tool call "mcp__business__biz_draft_validate": Unexpected non-whitespace character after JSON at position 896 (line 1 column 897)
```

文件：`runs/e2e/b2b-20261201/b2b-e2e-01/dsh/S1-revise-06/stderr.log`

## b2b-e2e-02::S3-initial-03（exit_code=1）

```text
dsh: MALFORMED_RESPONSE: Tool call "mcp__business__biz_draft_write": Unexpected non-whitespace character after JSON at position 1224 (line 1 column 1225)
```

文件：`runs/e2e/b2b-20261201/b2b-e2e-02/dsh/S3-initial-03/stderr.log`

## b2b-e2e-05 断言 3（`one_write_one_tool_call_one_trajectory`）

```json
{
  "ok": false,
  "S1": {
    "ok": false,
    "tool_calls": 1,
    "trajectory_tool_call": 2
  },
  "S2": {
    "ok": false,
    "tool_calls": 2,
    "trajectory_tool_call": 3
  }
}
```

同一个 args 的 `biz.revision.revise` 被调了两次（幂等重放）：网关记 1 行 `tool_calls`（复用）+ 1 条 `dedup_hit=true` 轨迹，于是 S1 轨迹 2 条 / 行 1 条、S2 轨迹 3 条 / 行 2 条。

对应 links（`mcp-links.ndjson` 里同一个 args_digest 出现两次的行）：

```json
[
  {
    "ts": "2026-12-01T12:53:04.203081+00:00",
    "idempotency_key": "task-0001:3",
    "http_status": 200,
    "args_digest": "sha256:43b1abb548706abd5…",
    "duplicate_of": "2026-12-01T12:52:53.844573+00:00"
  },
  {
    "ts": "2026-12-01T12:54:27.342206+00:00",
    "idempotency_key": "task-0003:2",
    "http_status": 200,
    "args_digest": "sha256:ece4295ce4a30882a…",
    "duplicate_of": "2026-12-01T12:54:20.838062+00:00"
  }
]
```

