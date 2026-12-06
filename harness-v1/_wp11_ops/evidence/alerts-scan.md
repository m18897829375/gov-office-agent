# 红线告警检查（P1-03 ③）

- **结论：PASS**　模式 `scan`
- 时间：2026-11-30T23:22:48.361601+08:00　sink：`_wp11_ops/alerts/alerts-scan.jsonl`
- 去重窗口：300.0 s

| 结论 | 检查项 | 实际 | 期望 |
|---|---|---|---|
| PASS | duplicate_side_effects | 0 | == 0 |
| PASS | verify_chain | 0 | 0 broken |
| PASS | forward_stalls | 0 | == 0 |
| PASS | waiting_sustained | 0.0 | < 5.0 s |
| SKIP | preemption_growth | 0 | no field |
| SKIP | kv_cache_saturation | 0 | no field |
| SKIP | ttft_p95 | 0 | no field |

## 七条红线

- 可观测层（复用 `obs/alerts.py`，判据未改）：`duplicate_side_effects` / `verify_chain` / `forward_stalls`
- 引擎层（本脚本）：`waiting_sustained`（`waiting>0` 持续）/ `preemption_growth` / `kv_cache_saturation`（>0.80）/ `ttft_p95`（>5 s）

> 阈值唯一来源：`ops/capacity.yaml` 的 `alerts:` 段。webhook 只读环境变量 `OPS_ALERT_WEBHOOK`，代码与证据里没有真实地址/密钥。
