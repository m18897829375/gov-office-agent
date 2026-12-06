# 容量/限流一致性核对（P1-03 ⑤）

- **结论：PASS**　PASS 57 / FAIL 0 / SKIP 3
- 声明文件：`C:/Users/ASUS/Desktop/agent开发项目/harness-v1/ops/capacity.yaml`
- 核对范围：local-files-only（不连远端、不重启服务）
- 时间：2026-11-30T23:22:48+08:00

| 结论 | 检查项 | 实际 | 期望 | 证据 |
|---|---|---|---|---|
| PASS | `schema.version` | present | present |  |
| PASS | `schema.name` | present | present |  |
| PASS | `schema.hardware` | present | present |  |
| PASS | `schema.engine` | present | present |  |
| PASS | `schema.priority` | present | present |  |
| PASS | `schema.pacer` | present | present |  |
| PASS | `schema.rate_limit` | present | present |  |
| PASS | `schema.alerts` | present | present |  |
| PASS | `schema.hygiene` | present | present |  |
| PASS | `rl.band` | 21–24 | 1 <= min <= max |  |
| PASS | `rl.min > engine.max_num_seqs` | 21 > 16 | 网关比引擎宽 | 排队放在 Pacer 前（可 429、可观测），不放 vLLM 内 |
| PASS | `rl.max / engine.seqs` | 1.5 | <= 2.0 | 队列不超过引擎容量 1 倍 |
| PASS | `pacer.max_in_flight == engine.max_num_seqs` | 16 vs 16 | 相等 | Pacer 的 pacing 目标必须就是引擎的并发槽位数 |
| PASS | `mnbt in [1024, max_model_len]` | 8192 in [1024, 65536] | 合理区间 | 一次调度批次不能小于 1K token，也不能超过模型上下文 |
| PASS | `mnbt >= seqs*256` | 8192 >= 4096 | 每档至少 256 token 的步进 | 8192 / 16 = 512 token/档，够一次 prefill 步进 |
| PASS | `0.5 < gmu <= 0.95` | 0.92 | 0.5 < gmu <= 0.95 | 0.92 留 8% 给激活/碎片 |
| PASS | `kv_cache_tokens >= seqs*mnbt` | 278000 >= 131072 | 16 路各 8192 token 的 KV 预算 | 278000 / (16*8192) = 2.12 倍 |
| PASS | `pacer.kv_high == alerts.kv_cache_high` | 0.8 vs 0.8 | 相等 | 不一致会导致告警在 Pacer 已经降速之后才响，或永远不响 |
| PASS | `pacer.forward_stall == alerts.waiting_sustained` | 5.0 vs 5 | 相等 | 同一个'卡住'判据不能有两个值 |
| PASS | `pacer.aging == priority.aging` | 60.0 vs 60.0 | 相等 | 优先级老化与 Pacer 老化必须是同一个时钟 |
| PASS | `rl.tiers 覆盖 [min,max] 且递增` | [21, 22, 23, 24] | 递增且首尾 21/24 |  |
| PASS | `priority 队列等待上限随权重递减` | [60, 180, 300] | 高优先级等待更短 |  |
| PASS | `engine.max_num_seqs == env-doc` | 16 | 16 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\doc\env-2026-11-27.md |
| PASS | `engine.max_num_batched_tokens == env-doc` | 8192 | 8192 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\doc\env-2026-11-27.md |
| PASS | `engine.gpu_memory_utilization == env-doc` | 0.92 | 0.92 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\doc\env-2026-11-27.md |
| PASS | `engine.max_model_len == env-doc` | 65536 | 65536 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\doc\env-2026-11-27.md |
| PASS | `engine.kv_cache_tokens == env-doc` | 278000 | 278000 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\doc\env-2026-11-27.md |
| PASS | `engine.version == env-doc` | 0.31.0 | 0.31.0 |  |
| PASS | `engine.enable_prefix_caching == env-doc` | true | true |  |
| PASS | `engine.enable_chunked_prefill == env-doc` | true | true |  |
| PASS | `pacer.aging_seconds == startup-log` | 60.0 | 60.0 | pacer-service.log |
| PASS | `pacer.cold_adapt_enabled == startup-log` | true | true | pacer-service.log |
| PASS | `pacer.cold_hit_recover == startup-log` | 0.8 | 0.8 | pacer-service.log |
| PASS | `pacer.cold_hit_threshold == startup-log` | 0.6 | 0.6 | pacer-service.log |
| PASS | `pacer.cold_max_in_flight == startup-log` | 12 | 12 | pacer-service.log |
| PASS | `pacer.cold_window_seconds == startup-log` | 60.0 | 60.0 | pacer-service.log |
| PASS | `pacer.cold_windows == startup-log` | 2 | 2 | pacer-service.log |
| PASS | `pacer.drain_gate_enabled == startup-log` | true | true | pacer-service.log |
| PASS | `pacer.drain_max_hold_seconds == startup-log` | 30.0 | 30.0 | pacer-service.log |
| PASS | `pacer.drain_waiting_threshold == startup-log` | 0 | 0 | pacer-service.log |
| PASS | `pacer.forward_stall_seconds == startup-log` | 5.0 | 5.0 | pacer-service.log |
| PASS | `pacer.kv_high == startup-log` | 0.8 | 0.8 | pacer-service.log |
| PASS | `pacer.kv_low == startup-log` | 0.7 | 0.7 | pacer-service.log |
| PASS | `pacer.length_routing == startup-log` | true | true | pacer-service.log |
| PASS | `pacer.max_body_bytes == startup-log` | 8388608 | 8388608 | pacer-service.log |
| PASS | `pacer.max_in_flight == startup-log` | 16 | 16 | pacer-service.log |
| PASS | `pacer.max_queue_wait_seconds == startup-log` | 300.0 | 300.0 | pacer-service.log |
| PASS | `pacer.pace_ms == startup-log` | 100 | 100 | pacer-service.log |
| PASS | `pacer.stall_seconds == startup-log` | 60.0 | 60.0 | pacer-service.log |
| PASS | `pacer.terminal_ttl_seconds == startup-log` | 86400.0 | 86400.0 | pacer-service.log |
| PASS | `pacer 核对覆盖` | 20 | >= 8 个键 | 键太少说明日志字段名变了，核对会变成空转 |
| PASS | `dsh.version == version-freeze.md` | 0.2.2-rc.5 | 0.2.2-rc.5 |  |
| PASS | `alerts.ttft_p95 > SLO p95` | 5000.0 > 3400.0 | 告警阈值必须比 SLO 松 | 否则健康态就会一直告警，告警失去信息量 |
| PASS | `thresholds.basis.engine == engine.version` | 0.31.0 | 0.31.0 | vLLM 0.31.0 @ 127.0.0.1:6017 |
| PASS | `gov-api.service ExecStart/port` | 8080 | 可解析端口 | /opt/gov/venv/bin/python /opt/gov/app/harness-v1/deploy/serve_api.py --host 127.0.0.1 --po |
| PASS | `gov-api.service ProtectSystem` | true | true |  |
| PASS | `obs/budgets.yaml` | true | true | 预算上限文件存在即可 |
| SKIP | `remote[E106]` | not-checked-locally | 远端生效值 | workspace/tasks/experiment-log.md §E106（远端实验日志，本机未镜像）；local_mirror=False |
| SKIP | `remote[E126]` | not-checked-locally | 远端生效值 | workspace/tasks/experiment-log.md §E126（远端实验日志，本机未镜像）；local_mirror=False |
| SKIP | `remote[gateway 21–24 实测]` | not-checked-locally | 21–24 路 | 本机不连远端。核对命令见 ops/check_capacity.py docstring 与 P1-03-REPORT.md「复核命令」：curl 网关 /metrics 看 ga |

## SKIP 的含义

SKIP 表示「这次没核」，不是「核过了没问题」。本轮 SKIP 分两类：

1. **远端生效值**（E106/E126 的 21–24 路）：本机不连远端，只能核本组数是否自洽；
2. **缺失的事实源**（某个本地文件不存在）：缺失即未核。
