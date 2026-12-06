# 红线告警检查（P1-03 ③）

- **结论：PASS**　模式 `dry-run`
- 时间：2026-11-30T23:22:47.509967+08:00　sink：`C:/Users/ASUS/Desktop/agent开发项目/harness-v1/_wp11_ops/alerts/alerts-20261130-dryrun.jsonl`
- 去重窗口：300.0 s
- 构造事件：7 条　落盘：16 行
- 第二轮 occurrences：{"duplicate_side_effects": 2, "verify_chain": 2, "forward_stalls": 2, "waiting_sustained": 2, "preemption_growth": 2, "kv_cache_saturation": 2, "ttft_p95": 2}

| 结论 | 检查项 | 实际 | 期望 |
|---|---|---|---|
| PASS | dry-run 首轮落盘条数 | 7 | 7 |
| PASS | dry-run 首轮全部未去重 | 0 | 0 |
| PASS | 同窗口内重复全部被去重 | 7 | 7 |
| PASS | occurrences 累加到 2 | [2] | [2] |
| PASS | 窗口外重新触发（去重只压窗口内） | [False] | [False] |
| PASS | 窗口外 occurrences 重置为 1 | [1] | [1] |
| PASS | 不同条件（control vs review 断链）不被误去重 | [False] | [False] |
| PASS | sink 全部是合法 JSON 行 | 0 | 0 |
| PASS | sink 行数 == 触发次数 | 16 | 16 |
| PASS | 每条记录带 fired_at + dedup_key | 16 | 16 |
| PASS | 去重键数 == 七条 + 1 个变体（互不混淆） | 8 | 8 |
| SKIP | webhook 通道 | env_present=False host_sha8=None | 未配置则 SKIP（不写真实地址） |

## 七条红线

- 可观测层（复用 `obs/alerts.py`，判据未改）：`duplicate_side_effects` / `verify_chain` / `forward_stalls`
- 引擎层（本脚本）：`waiting_sustained`（`waiting>0` 持续）/ `preemption_growth` / `kv_cache_saturation`（>0.80）/ `ttft_p95`（>5 s）

> 阈值唯一来源：`ops/capacity.yaml` 的 `alerts:` 段。webhook 只读环境变量 `OPS_ALERT_WEBHOOK`，代码与证据里没有真实地址/密钥。
