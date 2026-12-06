# 预算熔断 API 实测

- 任务：`task-0001`，租户 `t1`，限额 `daily_tokens=1000`

| 场景 | 状态码 | error.code | X-Budget-Warning |
|---|---:|---|---|
| 已用 500/1000（50%） | 200 | - | - |
| 已用 900/1000（90%） | 200 | - | 0.917 |
| 已用 1000/1000（100%） | 429 | budget_exhausted | - |

## /v1/usage

```json
{
  "tenant": "t1",
  "day": "2026-11-23",
  "tokens_in": 0,
  "tokens_out": 1034,
  "tokens": 1034,
  "cost": 0.0,
  "charges": 5,
  "limit": {
    "daily_tokens": 1000,
    "daily_cost": null,
    "warn_at": 0.8
  },
  "limited": true,
  "calibrated": false,
  "status": "block",
  "ratio": 1.034,
  "reasons": [
    "tokens_exhausted"
  ],
  "warn_at": 0.8
}
```

