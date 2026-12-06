# 对比实验 N：可观测后端三臂对照（报告）

> 任务 T25｜2026-11-24｜执行：子代理 t25-cmp-obs｜预登记：`design.md`（先写后跑）
> 结论先行：**M7 用自研 trace 树（A 臂）**。DSH 原生 OTel 只提供 **OTLP logs** 且默认 **FEEDBACK_ONLY**，在 headless 下 **0 导出**；Jaeger 本身可用但不产 trace；Langfuse core 离线需 4 个外部服务，不可采用。

## 1. 预登记假设 vs 实测

| 假设 | 实测 | 证据 |
|---|---|---|
| **H1** DSH 原生 OTel 导出 OTLP **logs**，不是 spans | ✅ **成立且更强**：`dsh-otel/lib/index.js` 只用 `LoggerProvider` + `BatchLogRecordProcessor`（`@opentelemetry/sdk-logs`），**`TracerProvider`/`SpanProcessor`/`startSpan` 计数全 0**；`session-telemetry-otel` 只调 `createSessionLogReporter` | `evidence/otel-package-static.txt` |
| **H2** `FEEDBACK_ONLY`：无 feedback 不导出 | ✅ 成立：3 轮显式指向捕获端点，**captured OTLP requests = 0**；再指向 Jaeger 1 轮，Jaeger 服务表仍只有自身 `jaeger` | `evidence/capture/requests.ndjson`（0 行）、`results/results.json` |
| **H3** 要做"每工具调用一个 span"，必须自写 instrumentation | ✅ 成立：DSH 无 trace 管线；我们的 A 臂树来自 `--json` 事件（`tool_call`/`tool_result` + `callId`），100% 覆盖 | `scripts/build_tree.py`、`results/A-r*-tree.json` |
| **H4** OTel 不产生 token 增量 | ✅ 成立：A/B 两臂 `inputMedian=25,594 / outputMedian=107` **完全相同**；墙钟 A 中位 5.441 s vs B 5.300 s（B 更快属噪声） | `results/results.json` |
| **H5** Langfuse core 离线需 ≥3 外部服务 | ✅ 成立：官方自托管需 **Postgres + ClickHouse + Redis/Valkey + S3 兼容对象存储**（+ web/worker 两个进程）；本机无 Docker/不允许装系统包 → `unavailable` | 本报告 §4；依赖项见官方自托管文档 |

## 2. 三臂 × 指标

| 指标 | A 自研（events+audit） | B DSH OTel → Jaeger | C Langfuse core |
|---|---|---|---|
| **链路完整率**（工具调用有 span 的比例） | **3/3 = 100%**（3 轮均 100%，树含 session→turn→step→tool） | **0/3 = 0%**（无 trace 管线；OTLP 导出 0 条） | 未验证（不可部署） |
| **墙钟**（3 轮中位） | 5.441 s | 5.300 s（与 A 同量级，**遥测开销 ≈ 0**） | — |
| **token 增量** | 基线 25,594 / 107 | **同样 25,594 / 107（+0）** | — |
| **离线可部署** | **0 外部服务**，纯事件/JSONL | 1 个服务（Jaeger 单二进制 66.7 MB，无 JVM/DB）；**但 DSH 不产数据** | **≥4 个外部服务** + 2 进程 |
| **与审计关联** | **`sessionId` + `callId` 直接 join**（audit 的 `call_id` 与 events 的 `callId` 同值） | 仅 logs 带 `sessionId`；**trace 侧无 callId** | 需自建 trace→audit 映射 |
| **查询能力** | grep/jq + `eval/report`（按任务/时间/错误） | Jaeger UI/API 可用（控制组已验证入库），但无 DSH trace | 功能最全，但不可离线 |
| **许可** | 自有 | Apache-2.0（Jaeger 23,443★，见 `00` §8） | MIT core + `ee/`（37,749★，只能评估 MIT 部分） |

## 3. 关键实验证据

1. **捕获服务器**（`scripts/otel_capture.py`，127.0.0.1:4318）：B 臂 3 轮 + 1 轮 Jaeger 指向，共 **0 条 OTLP 请求**（`requests.ndjson` 为空）。
2. **静态核对**（Electron asar-aware 读取安装版包源码）：`dsh-otel` 的 `LoggerProvider = 3`、`BatchLogRecordProcessor = 2`、**`TracerProvider = 0` / `SpanProcessor = 0` / `startSpan = 0`**；`session-telemetry-otel` 仅 `createSessionLogReporter`。
3. **Jaeger 控制组**（证明后端本身可用）：向 `POST /v1/traces` 发一条合成 OTLP/JSON trace → `GET /api/v3/services` 从 `{"services":["jaeger"]}` 变为 `{"services":["jaeger","t25-control"]}`；同时 **DSH 那一轮没有新增任何服务**。
4. **Jaeger 二进制**：`jaeger 2.23.0` windows-amd64，tarball 66,669,045 B（gh-proxy 8 段并发 54 s 下载），`jaeger.exe` sha256 `be0b2dab260d7722f6e772b7a3cb94c34c8c1d21abe6bb0476ada997478743a8` **与官方 checksums 逐位一致**。
5. **装配坑（操作性发现）**：在 profile 里 `insert` `sessionTelemetry-otel` 会失败——base bundle **已挂** `sessionTelemetry`，重复挂载报 `service "sessionTelemetry" has been registered`；正确覆盖点是官方 `DSH_TELEMETRY_OTLP_URL`（见适配器 README），本实验最终用该覆盖点跑通（无告警）。

## 4. Arm C（Langfuse core）为什么记 `unavailable`

- 官方自托管要求：**PostgreSQL**（事务）+ **ClickHouse**（可观测数据）+ **Redis/Valkey**（缓存/队列）+ **S3 兼容对象存储**，另有 **web + worker** 两个进程；本机既无 Docker 也不允许装系统包，**无法离线起**。
- 许可为 **MIT core + `ee/`**，只能评估 MIT 部分（T1 已记录）。
- 因此本臂 **无任何实测数字**（不补假数据）。

## 5. 判据与建议

| 判据 | A | B |
|---|---|---|
| J1 完整率 ≥95% | ✅ 100% | ❌ 0% |
| J2 墙钟开销 ≤10% | ✅ 0（基线） | ✅ ≈0 |
| J3 外部服务 ≤1 且可 vendor | ✅ 0 | ✅ 1（Jaeger 单二进制） |
| J4 审计可 join | ✅ `sessionId+callId` | ❌ trace 无 callId |
| J5 许可 | ✅ | ✅ Apache-2.0 |

**唯一建议：M7 采用 A（自研 trace 树）作为主观测**，落地方式：

1. `eval/`/新 `obs/` 增加 `trace_tree.py`：把 `--json` 事件 + `audit` 事件合成 `session→turn→step→tool` 树，带 `callId`，可直接 join 审计；
2. 需要 UI 时，把树导出为 **OTLP trace**（我们自写 span instrumentation：`session`/`turn`/`step`/`tool` 四层），再送 **Jaeger**——**不要依赖 DSH 的 OTel logs 通道**；
3. **不采用 Langfuse**（4 个外部服务，政务内网不可接受）；
4. **不把 DSH 原生 OTel 当 tracing**：它是 feedback 授权的会话日志通道，且默认不导出。

## 6. 本环境无法验证的部分

1. Langfuse core 三臂数据（不可部署，仅有依赖清单）；
2. DSH "触发 feedback 后"的 logs 导出内容（headless 下无法自然触发 feedback；未写插件去 `messageFeedback.put`）；
3. Jaeger v2 对 **OTLP logs** 的接收（本次 0 导出，未验证 Jaeger 是否接受 `/v1/logs`；生产也用不到，因为我们只关心 traces）；
4. 生产规模（>3 工具调用/任务、多轮对话）下的完整率与开销。

## 7. 产物

- `design.md`（预登记）、`report.md`（本文件）
- `scripts/`：`run_obs.ps1`、`otel_capture.py`、`build_tree.py`、`inspect_otel_pkg.js`、`fetch_jaeger.py`
- `results/`：`A-r{1,2,3}`、`B-r{1,2,3}`、`B-jaeger` 的 events/meta/tree、`results.json`
- `evidence/`：`capture/`、`otel-package-static.txt`、`jaeger.log`、`jaeger.exe` 校验
