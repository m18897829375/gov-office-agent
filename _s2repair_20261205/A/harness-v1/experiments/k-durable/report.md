# 对比实验 K/J 报告（T14）

> 预登记：`design.md`（先于数据生成）。本报告只陈述实测；未测项一律标 `unavailable`，不补数字。
> 环境：远端 `autodl-container-...` / Linux 5.15 / 96 vCPU / Python 3.12.3；引擎与 Pacer 未受影响（`vllm:num_requests_waiting` 跑前跑后 **0/0**）。

## 0. 结论摘要

| 项 | 结论 |
|---|---|
| **K 重复副作用** | 三臂**全部 0**（同一崩溃点：第 2 步副作用已落盘、提交点未到即 `os._exit(9)`） |
| **K 恢复墙钟（中位）** | 自研 **0.45 s** ｜ DBOS **1.60 s** ｜ Temporal **13.03 s** |
| **K 建议** | **保留自研 journal 作默认**；DBOS 作为"需要跨进程/分布式耐久"的候选；Temporal 仅在需要多 worker/长时编排时再评估 |
| **J 建议** | **写类工具默认开启 verify**：说谎工具漏检率 100% → 检出率 100%，误报 0，额外延迟 0.0096 ms |
| **M1 缺陷（K 暴露）** | `SeqIdGen` 进程内计数、**重启后主键冲突**，必须持久化 |

## 1. 环境与依赖（实测）

| 项 | 值 |
|---|---|
| 主机 | `Linux autodl-container-d56wh1f4uf-a6fd3de3 5.15.0-78-generic x86_64`，96 vCPU |
| Python | 3.12.3（独立 venv `/root/autodl-tmp/harness-k-durable/.venv`；**未动** `/root/autodl-tmp/venv` 生产环境） |
| Temporal | CLI **1.10.1**（Server 1.32.2），`temporal_cli_1.10.1_linux_amd64.tar.gz` 38,357,804 B，sha256 `4c1500e2ce2d4de136e5fe8852d9b7f82eb62f19b6b383b3e0c040519a9d20b1`；`temporal server start-dev --db-filename ./temporal.db --port 7233 --headless`（SQLite 持久化，**无 Docker/Postgres**） |
| Temporal SDK | `temporalio 1.36.1` |
| DBOS | `dbos 3.6.0`，`system_database_url=sqlite:///…`（**SQLite 系统库，未用 Postgres**；生产默认是 Postgres，见 §5 不确定项） |
| M1 依赖 | `sqlalchemy 2.0.48` / `PyYAML 6.0.3` / `jsonschema 4.25.1` |
| 引擎影响 | 跑前 `running=13 / waiting=0`（Pacer 浸泡在跑），跑后 `running=0 / waiting=0`；**未重启 vLLM、未改 `start_moe.sh`** |

## 2. K：三臂对照

**统一工作负载**：`read_doc`（可重放）→ `write_claim`（写，幂等键；副作用落盘后崩溃）→ `confirm`。每臂 **3 轮**，取中位数。

| 臂 | 崩溃注入 | 重复副作用 | 副作用次数 | 恢复墙钟（中位） | 接入行数（工作负载 + 驱动） | 依赖与服务 | 离线可部署 | 语义与我们的 boundary |
|---|---|---|---|---|---|---|---|---|
| **A 自研**（journal+幂等，SQLite） | `os._exit(9)`，rc=9 | **0** | 1 | **450.8 ms**（max 490.1） | 137 + 89 = **226** | Python 库 3 个；**无服务**；状态=SQLite+NDJSON | ✅ 纯文件 | ✅ journal `BEGIN/COMMIT` + gateway 幂等，`plan()` 直接对应 durability boundary |
| **B Temporal** | worker `os._exit(9)` | **0** | 1 | **13,033 ms**（max 13,034） | 95 + 113 = **208** | CLI 单二进制 38 MB + **server 进程** + worker；状态=server SQLite | ✅ 静态二进制，无需 Docker/PG | ✅ 确定性 workflow + 副作用 activity（与本项目 boundary 可映射），但**编排要改写成 workflow** |
| **C DBOS**（3.6.0 + SQLite 系统库） | 进程 `os._exit(9)` | **0** | 1 | **1,596.9 ms**（max 1,606.0） | 99 + 92 = **191** | Python 包；**无外部服务**（SQLite）；生产默认 Postgres | ✅ 可 SQLite | ✅ `@DBOS.workflow` + `@DBOS.step`，自动恢复未完成 workflow |

**"接入行数"口径**：把三步工作负载接进该框架的**新增代码**（工作负载 + 驱动），不含框架本体；只算工作负载则 A=137 / B=95 / C=99，**均 ≤200**。三臂的驱动都包含崩溃注入与轮次编排，故一并列出。

### 2.1 预登记判据

| 判据 | A | B | C |
|---|---|---|---|
| 重复副作用 = 0 | ✅ | ✅ | ✅ |
| 恢复 ≤ 10 s | ✅ 0.45 s | ❌ 13.03 s（按本次配置：activity `start_to_close=2 s` + 重试退避；**可调**） | ✅ 1.60 s |
| 接入 ≤ 200 行（工作负载） | ✅ 137 | ✅ 95 | ✅ 99 |
| 离线可部署 | ✅ | ✅ | ✅ |
| 许可 | 自有 | MIT（CLI/SDK） | MIT |
| 语义一致 | ✅ | ✅（需改写） | ✅（需改写） |

### 2.2 运维复杂度（每项 1–5，越低越好）

| 臂 | 起服务 | 备份 | 升级 | 故障诊断 | 合计 |
|---|---|---|---|---|---|
| A 自研 | 1（无服务） | 1（拷 3 个文件） | 1 | 2（日志/审计清晰） | **5** |
| B Temporal | 3（server + worker + namespace） | 2（server SQLite） | 3（server 与 SDK 版本要匹配） | 3（需 CLI 查 workflow 历史） | **11** |
| C DBOS | 2（进程内，起库即用） | 2（系统库文件） | 2 | 2 | **8** |

## 3. 关键发现（自研臂的真实缺陷）

`gov_harness.models.SeqIdGen` 是**进程内**计数器：恢复进程从 `tc-0001` 重新开始，与崩溃前已落库的 `tool_calls.id` **主键冲突**（`UNIQUE constraint failed: tool_calls.id`）。

- 影响：只要"崩溃后还要继续产生新的工具调用"（本例的第 3 步），自研臂就起不来；M1 原有 `run_replay` 恰好没有崩溃后的新调用，所以没暴露。
- 本实验的处理：在恢复进程里按已落库条数**续号**（`rt.ids._counters["tc"] = len(existing)`），仅为让实验继续；**这不是修复**。
- 修复建议（M3）：把 ID 计数器持久化（DB 序列或 `state` 表），或在 `SeqIdGen` 初始化时从存储里取最大值；并补一条"崩溃→恢复→再调用"的回归用例。
- **→ 已于 T15 修复并复跑，见 §7**（`StateStore.id_sequence` + `StoreIdGen`，默认装配生效；实验侧续号 workaround 已删除）。

## 4. J：事实层（receipt/verify）

N=50/臂 × 3 轮（诚实工具 / 说谎工具 × verify 开/关）：

| 指标 | 实测（中位） | 判据 | 结论 |
|---|---|---|---|
| verify **关**：说谎工具漏检率 | **100%** | — | 全被当成功放过 |
| verify **关**：诚实工具误报率 | 0% | — | — |
| verify **开**：说谎检出率 | **100%** | ≥95% | ✅ |
| verify **开**：诚实误报率 | **0%** | ≤2% | ✅ |
| verify **开**：额外延迟 | **0.0096 ms/次** | ≤5 ms | ✅ |

**结论**：写类工具**默认开启 verify**；成本可忽略，收益是"把自称成功与事实成功分开"。

## 5. 最终建议（唯一）

1. **K：保留自研 journal 作默认持久化**。
   - 理由：恢复最快（0.45 s）、零外部服务、已与 gateway/audit 集成、语义与 `durability boundary` 一一对应；DBOS/Temporal 都需要把编排改写成它们的 workflow 模型，属于"换架构"而不是"换库"。
   - **前置条件**：~~先修 §3 的 ID 持久化缺陷；补"崩溃→恢复→再调用"回归。~~ **已完成（T15，见 §7）**。
2. **DBOS 作为候选**（需要时）：3.6.0 支持 SQLite 系统库，恢复 1.6 s、MIT、接入 99 行；若将来要多进程/多机分发或需要成熟的 workflow 管理台，再评估（生产要配 Postgres）。
3. **不采用 Temporal（24,566★）的逐条依据**：① 需要常驻 server + worker 两个进程，运维分 11 vs 5；② 恢复 13 s（按本次配置），比自研慢约 29×；③ 接入虽只有 95 行，但**必须把业务编排改写成 workflow/activity**，等于重写运行模型；④ 单二进制 38 MB，虽可离线但需版本对齐（server 1.32.2 / SDK 1.36.1）。**它不是"不满足能力"，而是"当前规模不需要"**——若出现多 worker、跨机分发、长时（小时级）编排的需求，应重新评估。
4. **不采用 DBOS 作默认**的逐条依据：① 同样要求改写编排模型；② 生产默认 Postgres，与"单机 SQLite 起步"的当前形态不一致；③ 3 步链路上 1.6 s vs 0.45 s 的恢复差没有业务意义。
5. **J：写类工具默认 verify 开**；读类工具不需要。

## 6. 不确定项（如实）

1. **Temporal 的 13 s 是"本次配置"的结果**：`start_to_close_timeout=2 s` + 最多 4 次重试 + 退避；用 heartbeat 或更短超时可显著降低，**不能当作 Temporal 的固有恢复时间**。
2. **DBOS 用 SQLite 系统库**：生产默认 Postgres，本实验未验证 Postgres 路径；也未验证多 worker 恢复。
3. **A 臂的恢复墙钟包含 Python 进程启动（~0.4 s）**；三臂都含进程启动，但 DBOS 额外含其初始化与迁移。
4. **崩溃点单一**：只注入"副作用后、提交前"的硬崩溃，没有测网络分区、磁盘满、DB 损坏。
5. **LOC 是"接通工作负载"的最低实现**，不含生产所需的错误处理、配置、指标；三臂的口径已在 §2 写明。
6. 本机（Windows）也跑过 A 臂（恢复 900 ms），报告以 Linux 数据为准，不混用。

## 7. 修复后复跑（T15）

### 7.1 修的是什么

`gov_harness.models.SeqIdGen` 是进程内计数器 → 恢复进程从 `tc-0001` 重来 → 与已落库 `tool_calls.id` 主键冲突。T15 把 ID 分配改为**持久化原子分配**：

| 组件 | 位置 | 作用 |
|---|---|---|
| `id_sequence(kind PK, next)` | `state.py`（第 8 张表，内部记账，不属 04 §3.3 的业务 7 表） | 每类 ID 的下个待分配值 |
| `StateStore._seed_sequence/next_id` | `state.py` | 旧库按现有最大编号播种；`INSERT OR IGNORE` + `UPDATE … RETURNING next` 单事务原子自增 |
| `StoreIdGen` | `state.py` | `IdGen` 实现，格式仍 `<kind>-0001`；`build_runtime` 默认装配 |
| `SeqIdGen` | `models.py` | **保留**，仅供确定性单测注入（显式 `ids=` 仍优先） |

### 7.2 回归（本机）

- 新增 `tests/test_id_sequence.py`：6 例（重启续号、旧库播种 `tc-0007`→`tc-0008`、8 线程 × 20 并发唯一、`task`/`ap` 同类持久化、显式 `SeqIdGen` 优先、崩溃重放 `dup=0`）；
- 全量：**170 passed**（原 164 + 6），无既有用例改动。

### 7.3 远端复跑（去掉 workaround）

`arms/selfbuilt_arm.py` 的 `rt.ids._counters["tc"] = len(existing_calls)` 续号 workaround **已删除**；在 Linux（`.venv`，`HARNESS_SRC=m1/src`）重跑 3 轮：

| 轮 | child rc | pending | 恢复墙钟 | 重复副作用 | 最终副作用 | step3 | 审计链 |
|---|---:|---:|---:|---:|---:|---|---|
| 1 | 9 | 1 | 420.6 ms | **0** | 1 | ok | ok |
| 2 | 9 | 1 | 415.0 ms | **0** | 1 | ok | ok |
| 3 | 9 | 1 | 423.2 ms | **0** | 1 | ok | ok |

中位数 **420.553 ms**、最大 423.198 ms（修复前带 workaround 的基线为同量级）；`duplicate_side_effects_all_zero / effect_count_all_one / step3_ok_all / audit_chain_ok_all` 全为 `true`。
证据：`results/linux/selfbuilt-fixed.json`（远端原始结果另存 `results/armA-selfbuilt.pre-t15.json` 作对照）。

**结论**：K 臂 A 的"保留自研 journal 作默认"不再有前置缺陷；§5 建议 1 的前置条件关闭。
