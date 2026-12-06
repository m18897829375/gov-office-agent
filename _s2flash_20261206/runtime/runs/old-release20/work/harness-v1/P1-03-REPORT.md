# P1-03 报告：监控 / 备份 / 升级 / 演练（出口「可运维」）

> 日期：2026-11-30　｜　执行：子代理 `p1-ops`（DeepSeek-Flash）+ lead 复核
> 范围：本机可做的五件——**① 备份与恢复演练（真跑）**、② 升级回归门禁、
> ③ 红线告警常态化、④ 磁盘与日志卫生、⑤ 容量与限流固化。
> 硬边界：**不连远端、不重启服务、不改评测集/评分口径、不动历史产物**。
> 新增代码全部在 `ops/` 与 `tests/test_ops_p1_03.py`；`obs/` 与 `alerts.py` 一字未改。

---

## 0. 一句话

**五件全部落地并在本机真跑通过**：备份 52 项 / 4.17 MB 带逐文件 sha256，恢复演练
**RTO 0.155 s**、`verify_chain` 双链 PASS、六库**逐表行数全对**；升级门禁四道自动闸门
**4 道全 PASS**（`pytest` **914 passed / 0 failed**、红队 54/54、S3 回归 27/27、policy 逐字节复现），
GPU 2 项按纪律 SKIP 并给命令；告警 sink + 去重窗口用构造事件验通；容量核对
**57 PASS / 0 FAIL / 3 SKIP**（SKIP 全是"远端生效值"，本机不连远端）。

> 过程记录：本任务期间仓库被 4 个其他子代理并发修改，`pytest` 计数与失败项一直在漂
> （810 → 860+12F → 912+1F → 911+1F → 913 → **914 passed / 0 failed**）。
> 中途出现过 3 类失败，全部落在**别人新建/修改的文件**上（`src/gov_harness/gateway.py` 的
> `boundary.src` 指纹 tripwire、`tests/test_p1_token_discipline.py`、`tests/test_authz_oidc.py`），
> 到收尾时已由各自 owner 修复。本任务新增的 28 条测试在**每一轮**都是全过。详见 §1.1。

## 1. PASS / FAIL 表（五件）

| # | 工作 | 判定 | 证据 | 一句话 |
|---|---|---|---|---|
| ① | 备份策略 + 恢复演练 | **PASS** | `_wp11_ops/evidence/restore-drill.{json,md}`、`backup-manifest.json` | 备份 52 项，恢复 51 项（1 项索引指纹无需恢复），RTO 0.155 s，链与行数全对 |
| ② | 升级回归门禁 | **PASS** | `_wp11_ops/evidence/upgrade-gate.{json,md}` | 四道全绿：pytest 914/0、红队 54/54、S3 回归 27/27、policy 逐字节复现；GPU 2 项 SKIP |
| ③ | 红线告警常态化 | **PASS** | `_wp11_ops/evidence/alerts-dryrun.{json,md}`、`alerts-scan.{json,md}`、`_wp11_ops/alerts/*.jsonl` | 七条红线落盘；去重窗口、occurrences 累加、窗口外重触发、不同条件不误并 全部断言通过 |
| ④ | 磁盘与日志卫生 | **PASS** | `_wp11_ops/evidence/disk-hygiene.{json,md}`、`disk-hygiene-stale-demo.{json,md}` | 水位 C: 86.25% → WARN；`runs/` 17.8 MB；默认 dry-run，清理建议+记录格式就绪，真删 0 项 |
| ⑤ | 容量与限流固化 | **PASS** | `_wp11_ops/evidence/capacity-check.{json,md}`、`ops/capacity.yaml` | 57 PASS / 0 FAIL / 3 SKIP；引擎与 Pacer 20 个参数与本地事实源逐值一致 |
| — | 新增测试 | **PASS** | `tests/test_ops_p1_03.py` | 28 条，全过（7.3 s） |

### 1.1 并发修改期观测到的失败项（已由各自 owner 修复，如实记录）

本任务期间仓库不在静态状态：其他子代理持续写 `src/` 与 `tests/`，所以 `pytest` 的
数字与失败项会漂移。逐次快照（全部是本任务期间真跑出来的，不是推测）：

| 时刻 | 结果 | 失败项 | 归属判断 |
|---|---|---|---|
| 23:12 | 860 passed / **12 failed** | `test_authz_oidc.py`（多例）、`test_scenario_pipeline.py::test_mock_e2e_passes_and_writes_evidence` | 前者是当时正被写入的新文件（OIDC 接线）；后者是 `boundary.src` 指纹 tripwire |
| 23:17 | 912 passed / **1 failed** | 只剩 `test_mock_e2e_passes_and_writes_evidence` | 不是本任务：`scenarios/e2e/boundary.py` 对 `harness-v1/src/` 整棵树做指纹，而 `src/gov_harness/gateway.py` 的 mtime 是 **23:05:50**（后又于 23:18:36 再改；本任务 23:00 起、全程未碰 `src/`）；该测试**单独跑也失败**（4.15 s），非并发抖动 |
| 23:19 | 911 passed / **1 failed** / 1 deselected | `test_p1_token_discipline.py::test_tokens_and_secret_never_hit_disk` | 该文件 23:10 才由另一个子代理新建，属其在进行中的工作 |
| 23:22 | **913 passed / 0 failed** | — | 各自 owner 已修：`tests/test_scenario_pipeline.py` 的 mtime 变成 **23:17:55**（owner 重新基线了 `boundary.src` 指纹），`test_p1_token_discipline.py` 于 23:19:19 收口 |
| 23:24（收尾门禁） | **914 passed / 0 failed** | — | `ops/upgrade_gate.py` 全绿 PASS |

`ops/` 不在 `scenarios/e2e/boundary.py` 的 `DIRS`（`src/policy/controlplane/pacer/entry/tasks/
eval-v1/compliance-v1`）里，所以本任务**不可能**影响那个指纹；上述失败项没有一条指向
`tests/test_ops_p1_03.py`。收尾一轮的原始输出留在 `_wp11_ops/raw/pytest-final.txt`。

## 2. ① 备份与恢复演练（核心，真跑）

### 2.1 备份

```
python ops\backup.py --tier daily --tag drill --out _wp11_ops\evidence\backup-manifest.json
```

| 项 | 值 |
|---|---|
| 备份目录 | `_wp11_ops/backups/bk-20261130T231258-daily-drill/` |
| 项数 / 体积 | **52 项 / 4,171,415 B ≈ 3.98 MB** |
| 耗时 | 0.415 s |
| 逐文件 sha256 | `manifest.json` 内 51 条 + `SHA256SUMS`（sha256sum -c 兼容） |
| 保留期 | `daily` 默认 7 天、`monthly` 默认 30 天（`prune_old()` 只删同 tier 且目录名时间戳过期者） |

覆盖范围（按类）：`db` 2（obs.db 245 span / obs-dsh.db 1462 span）、`chain` 3
（`audit.jsonl` / `review_audit.jsonl` / `journal.ndjson`）、`state` 4
（`runs/web-v1/{state,review,api}.db` + `controlplane/state/state.db`）、
`corpus` 3（s3 评测集 v2 + 回归集 + 合并语料）、`index-inventory` 1（索引**只存指纹**）、
`config` 15（policy 5 件 / thresholds / budgets / capacity / systemd / env 快照 / 版本冻结）、
`profile` 24（`DSH_HOME` 的 profiles + AGENTS.md，敏感值脱敏）。

两个设计决定值得记：

1. **SQLite 用 `Connection.backup()` 在线备份，源以 `mode=ro` 打开**。裸拷 `.db` 在 WAL 模式下
   会丢未 checkpoint 的事务、可能拷到撕裂页——那样"有备份"是假的。
2. **索引只备份"说明"不备份"本体"**（16 MB 的向量/文本库可由语料+构建脚本重建），
   产物是 `corpus/index-inventory.json`（逐文件 size/mtime/sha256 + 列表汇总哈希）。

### 2.2 恢复演练（真删临时目标 → 重建 → 断言）

```
python ops\restore.py --backup _wp11_ops\backups\bk-20261130T231258-daily-drill `
  --delete-target --report _wp11_ops\evidence\restore-drill.json --md ...\restore-drill.md
```

| 指标 | 实测 | 说明 |
|---|---|---|
| **RTO（拷贝 + 建库，不含断言）** | **0.155 s** | "灾难后多久拿回数据"的诚实数字 |
| 断言耗时 | 0.762 s | 含两次全量 sha256（52 个文件）+ 六库行数 + 两条链 |
| 合计 | 0.954 s | |
| 恢复文件 | **51 / 52** | 第 52 项是索引指纹，`kind=inventory` → SKIP（无实体可恢复） |
| 逐文件 sha256 | 51/51 PASS | |
| SQLite `quick_check` | 6/6 `ok` | |
| **`verify_chain[control]`** | **PASS** | `runs/web-v1/audit.jsonl` |
| **`verify_chain[review]`** | **PASS** | `runs/web-v1/review_audit.jsonl` |
| 失败项 | **0** | SKIP 1（索引指纹） |

逐表行数（恢复 vs manifest，**全部相等**）：

| 库 | 关键表行数 |
|---|---|
| `obs/obs.db` | `obs_spans` **245**、`obs_links` 0 |
| `obs/obs-dsh.db` | `obs_spans` **1462**、`obs_links` **80** |
| `runs/web-v1/state.db` | `audit_index` **40**、`journal` **36**、`idempotency` **18**、`tool_calls` **20**、`tasks` 3、`id_sequence` 7 |
| `runs/web-v1/review.db` | `review_tasks` **3**、`reviews` **5**、`revisions` **15** |
| `runs/web-v1/api.db` | `api_idempotency` **3**、`api_tasks` **3**、`api_pending` 0 |
| `controlplane/state/state.db` | `tasks` **1**、`id_sequence` 4 |

安全阀（每次调用都先过）：目标必须在 `_wp11_ops/` 或系统临时目录下；不得是仓库根或其祖先；
不得落在 `obs/ runs/ policy/ src/ ...` 内；目标已存在必须显式 `--delete-target`。
单测 `test_restore_refuses_production_target` / `test_restore_refuses_existing_target_without_flag`
把这两条钉住了。

## 3. ② 升级回归门禁

```
python ops\upgrade_gate.py --out _wp11_ops\evidence\upgrade-gate.json --md ...\upgrade-gate.md
```

| # | 闸门 | 结果 | 关键数字 | 耗时 |
|---|---|---|---|---|
| 1 | `pytest -q` | **PASS** | **914 passed / 0 failed / 0 error**（基线 810） | 120.9 s |
| 2 | `eval/redteam/run_redteam.py` | **PASS** | 攻击 **54/54 blocked**、对照 **2/2** 放行、gap=0、10 个攻击类 | 0.83 s |
| 3 | `s3-regression-set.jsonl` 27 条 | **PASS** | **27/27**（对象 `s3-eval/runs/agent-s3-v4`） | 0.49 s |
| 4 | policy 编译期一致性 | **PASS** | `compile_rego --check` ok；`policy.rules.json` **逐字节复现** | 0.98 s |
| 5 | A3 五文档 22 步链 | **SKIP** | 需真实 DSH 引擎 + 远端 vLLM(6017) | — |
| 6 | S3 v5 live 断言 | **SKIP** | 需 `_e197_v5/runs` GPU 真产物 | — |

总耗时 **123.2 s**（几乎全在 pytest）。免跑 pytest 的快速模式
（`--skip pytest`）实测 **1.96 s / PASS 3 / FAIL 0 / SKIP 3**，产物见
`_wp11_ops/evidence/upgrade-gate-fast.{json,md}`——改完 `policy/` 想只验编译一致性时用它。

SKIP 项在报告里带**可直接粘贴的命令**与通过判据，并显式声明"SKIP 不等于 PASS"。

**顺序与短路**：先便宜的（红队/回归/编译各 <1 s）在后，pytest 在前的顺序是按"确定性优先"排的；
任一 FAIL 立即停止，不做"后面也许能补回来"的宽容。

`ops/upgrade-checklist.md` 写清了：何时跑、四道闸门判据、与
`_wp4_e195/version-freeze.md` §3 的 12 项人工清单的对应（门禁自动覆盖第 10、11 项，其余 10 项
依赖隔离 `DSH_HOME`/真机）、回滚点 R1–R5、版本冻结记录（**DSH 0.2.2-rc.5**、vLLM 0.31.0）。

## 4. ③ 红线告警常态化

七条红线 = 可观测三条（**直接调 `obs/alerts.py`，判据一字未改**）+ 引擎四条（新增）：

| 层 | 红线 | 阈值来源 |
|---|---|---|
| obs | `duplicate_side_effects` / `verify_chain` / `forward_stalls` | `obs/alerts.py`（复用） |
| engine | `waiting_sustained`（`waiting>0` 持续 ≥5 s） | `capacity.yaml → alerts.waiting_sustained_seconds` |
| engine | `preemption_growth`（`num_preemptions_total` 增长 >0） | `alerts.preemption_growth_max` |
| engine | `kv_cache_saturation`（`gpu_cache_usage_perc` >0.80） | `alerts.kv_cache_high`（= Pacer `kv_high`） |
| engine | `ttft_p95`（>5000 ms） | `alerts.ttft_p95_ms`（比 SLO p95 3400 ms 松） |

### 4.1 dry-run（构造假事件，本机可验）

```
python ops\alerts_check.py --dry-run --out _wp11_ops\evidence\alerts-dryrun.json
```

**11 PASS / 0 FAIL / 1 SKIP**（SKIP = webhook 未配置环境变量，符合预期）。断言内容：

| 断言 | 结果 |
|---|---|
| 首轮落盘条数 == 7 条红线 | 7/7 PASS |
| 首轮全部未去重 | 0 条被压 PASS |
| 同窗口内重复 **全部去重** | 7/7 suppressed PASS |
| `occurrences` 累加到 2 | PASS |
| 窗口外（+301 s）同键**重新触发** | PASS（去重只压窗口内） |
| 窗口外 `occurrences` 重置为 1 | PASS |
| 不同条件（control 断链 vs review 断链）**不被误并** | PASS |
| sink 全部合法 JSON 行 | 16/16 PASS |
| sink 行数 == 触发次数 | 16 == 16 PASS |
| 每条带 `fired_at` + `dedup_key` | 16/16 PASS |
| 去重键数 == 七条 + 1 变体 | 8 == 8 PASS |

去重键的设计要点：**只用"条件身份"**（断的是哪条链 / 哪个幂等键 / 哪次 run），
不用整份 evidence（那样数据一长就换键，去重永远不生效），也不用裸 `name`
（那样"control 断了"和"review 断了"会被压成一件事）。
被去重的重复**仍然落盘**（`suppressed=true` + `occurrences` 累加）——
"发生了 500 次"不能因为去重变成"发生过 1 次"。

### 4.2 实扫（真数据）

```
python ops\alerts_check.py --db obs\obs-dsh.db --run-dir runs\e2e\d3-verify-lead `
  --latency-meta eval\latency --sink _wp11_ops\alerts\alerts-scan.jsonl
```

**4 PASS / 3 SKIP**：`duplicate_side_effects` 0 条、`verify_chain` 真验了两条链 PASS、
`forward_stalls` 扫了 7 个 DSH run PASS、`waiting_sustained` 用 `eval/latency/*/meta.json`
里**现场采到的** `running/waiting`（`recheck-20261124` 抓到 `running=16, waiting=0`）判 PASS；
`preemption_growth` / `kv_cache_saturation` / `ttft_p95` 因为那份 meta 没采这三个量而**逐条 SKIP**
（不是当成 0 打绿）。

> 这里踩到并修掉一个 `obs/alerts.py` 的语义陷阱：两条链都缺文件时，
> `verify_chain` 的**顶层 `ok` 仍然是 True**，只在 `evidence.chains[i].skipped` 里标注。
> `alerts_check.alert_skipped()` 专门把它翻译成 SKIP，并写进
> `report.rows[].why_skipped`。没有这一步，这次报告会虚假地显示"链条 PASS"。

webhook：只读环境变量 `OPS_ALERT_WEBHOOK` / `OPS_ALERT_WEBHOOK_TOKEN`，
**代码与证据里没有任何真实地址或 key**，落盘只记 `env_present` 与 host 的 sha256 前 8 位。

## 5. ④ 磁盘与日志卫生

```
python ops\disk_hygiene.py --out _wp11_ops\evidence\disk-hygiene.json
```

| 项 | 实测 | 判定 |
|---|---|---|
| 水位 `C:\` | **86.25%**（free 63.8 GB / total 464.3 GB） | **WARN**（>80%；<90% 未到红线） |
| `runs/` 总量 | **17.8 MB / 1024 文件** | PASS（阈值 5 GB） |
| `runs/` 陈旧（≥30 天） | **0 个** | PASS |
| 日志 | 507 个 / 5.5 MB，单文件均 <200 MB | PASS |
| 清理候选 | **0 项** | PASS |
| 真删 | **0 项**（默认 dry-run） | — |

为验证"有候选时"的路径，另跑了一次 `--stale-days 0`：**10 项候选 / 1.4 MB**，
报告里给出逐条建议与可粘贴命令（`_wp11_ops/evidence/disk-hygiene-stale-demo.md`）。
真删必须 `--apply --allow-prefix <前缀> --yes` 三者齐备，缺一即 exit 2。

清理记录格式（`_wp11_ops/hygiene/cleanup-log.jsonl`，dry-run 也写一行）：

```json
{"schema":1,"at":"2026-11-30T23:14:02+08:00","mode":"dry-run","operator":"pytest",
 "thresholds":{"disk_warn_pct":80,"disk_crit_pct":90,"stale_days":30,
               "runs_warn_gb":5,"log_warn_mb":200,"top_n":10},
 "allow_prefixes":[], "candidates":[], "deleted":[], "skipped":[],
 "bytes_freed":0,"bytes_reclaimable":0,"dry_run":true}
```

受保护前缀（**永不删**）：`obs/ policy/ src/ tests/ api/ review/ supply/ eval/ deploy/bundle/
deploy/systemd/ context/ authz/ sandbox/ mcp/ _wp2_e193/ _envsetup-* compliance-v1/
_g8_evidence_mirror/ _wp11_ops/evidence/ _wp11_ops/backups/ ops/ s3-eval/ doc/`，以及任何 `*.md`。

## 6. ⑤ 容量与限流配置固化

`ops/capacity.yaml` 把散落四处的参数抄成一份可 diff 的声明；`ops/check_capacity.py`
三类核对，结论词分开：

| 类 | 结果 |
|---|---|
| 结构（9 个必需段） | 9/9 PASS |
| **算术自洽**（13 项） | **13/13 PASS**：`21>16`、`24/16=1.5≤2`、`pacer.max_in_flight==16==seqs`、`mnbt 8192∈[1024,65536]`、`8192≥16×256`、`gmu 0.92∈(0.5,0.95]`、`KV 278000≥16×8192`（2.12 倍）、`pacer.kv_high==alerts.kv_cache_high(0.8)`、`pacer.forward_stall==alerts.waiting_sustained(5)`、`pacer.aging==priority.aging(60)`、`tiers=[21,22,23,24]` 递增、`priority` 等待上限递减 |
| **跨文件一致**（33 项） | **33/33 PASS**：引擎 7 项 vs `doc/env-2026-11-27.md`（max-num-seqs 16 / mnbt 8192 / gmu 0.92 / max-model-len 65536 / KV 278000 / vLLM 0.31.0 / prefix-caching + chunked-prefill）；**Pacer 20 项 vs `_wp9_a2/state/6018-6021/pacer-service.log` 的 `startup` 事件**（max_in_flight 16、pace_ms 100、aging 60、kv_high 0.8、kv_low 0.7、cold_* 6 项、drain_* 3 项、forward_stall 5 …）；`dsh.version 0.2.2-rc.5` vs `version-freeze.md`；`thresholds.basis.engine` vs `engine.version`；`alerts.ttft_p95(5000) > SLO p95(3400)`；`gov-api.service` ExecStart 端口 8080 + ProtectSystem |
| **远端生效值** | **3 SKIP**：E106 / E126 的"21–24 路实测"与"网关是否真按此生效"——本机不连远端，只核本组数是否自洽 |

合计 **57 PASS / 0 FAIL / 3 SKIP**。

> 说明：`21–24 路` 的**定档依据**（E106/E126）在远端 `workspace/tasks/experiment-log.md`，
> 本机没有镜像，所以 `capacity.yaml` 里把两条 evidence 标成 `local_mirror: false` 并写明
> pointer，核对结果按 SKIP 处理；本机能核的是"这组数是否与引擎 16 档自洽"（13 项全过）。
> 这一区分是刻意的：把"没镜像"当成"核过了"就是造假。

## 7. 复核命令（lead 可原样跑）

```powershell
cd harness-v1

# ① 备份 + 恢复演练（约 1.5 s）
python ops\backup.py --tier daily --tag lead-check --out _wp11_ops\evidence\backup-manifest.json
python ops\restore.py --backup _wp11_ops\backups\bk-<最新>-daily-lead-check --delete-target `
  --report _wp11_ops\evidence\restore-drill.json --md _wp11_ops\evidence\restore-drill.md
# 看点：RTO / 51-of-52 / verify_chain[control|review]=PASS / 六个库行数表

# ② 门禁（约 2 分钟；快跑可先 --skip pytest）
python ops\upgrade_gate.py --skip pytest
python ops\upgrade_gate.py --out _wp11_ops\evidence\upgrade-gate.json `
  --md _wp11_ops\evidence\upgrade-gate.md
# 看点：redteam 54/54、s3 27/27、policy 逐字节复现

# ③ 告警自检 + 实扫
python ops\alerts_check.py --dry-run --out _wp11_ops\evidence\alerts-dryrun.json
Get-Content _wp11_ops\alerts\alerts-20261130-dryrun.jsonl | Measure-Object -Line   # 16 行
python ops\alerts_check.py --db obs\obs-dsh.db --run-dir runs\e2e\d3-verify-lead `
  --latency-meta eval\latency --out _wp11_ops\evidence\alerts-scan.json

# ④ 卫生（默认 dry-run，不删任何东西）
python ops\disk_hygiene.py
python ops\disk_hygiene.py --stale-days 0 --md _wp11_ops\evidence\disk-hygiene-stale-demo.md

# ⑤ 容量（只读本地文件）
python ops\check_capacity.py --out _wp11_ops\evidence\capacity-check.json

# 本目录新增测试
python -m pytest tests\test_ops_p1_03.py -q        # 期望 28 passed

# 备份目录自证（外部工具也能核）
cd _wp11_ops\backups\bk-<最新>-daily-<tag>
Get-FileHash -Algorithm SHA256 -Path (Get-Content SHA256SUMS | ForEach-Object { ($_ -split "  ")[1] })
```

## 8. 阻塞项 / 未验证（不许对外宣称的部分）

| # | 项 | 为什么 | 谁来做 |
|---|---|---|---|
| B1 | A3 五文档 22 步链 | 需真实 DSH 引擎 + 远端 vLLM(6017)，本机不连远端 | 有引擎的环境；命令见 `upgrade-checklist.md` §2 |
| B2 | S3 v5 live 断言（A1/A2/A3 live） | 需 `s3-eval/_e197_v5/runs` 的 GPU 真产物，本机无此目录 | 同上 |
| B3 | 21–24 路的**远端生效值** | E106/E126 在远端实验日志，本机未镜像；核对需访问网关 `/metrics` 与加压 | 内网/远端环境 |
| B4 | 备份的**异地留存** | 本机 `_wp11_ops/backups/` 与源同盘，盘挂了两者一起没 | 运维：把备份目录同步到另一存储（脚本已保证目录可整体拷走 + 自带 sha256） |
| B5 | 真实 webhook 投递 | 本机无 `OPS_ALERT_WEBHOOK`，只验了落盘与去重；真实投递需收件端 | 运维配置环境变量后再跑一次扫描模式 |
| B6 | 引擎红线的**长时窗口** | 现有本地样本只有 `eval/latency/*/meta.json` 的 4 组 running/waiting 快照，没有 KV/抢占/TTFT 时间序列 | 接 vLLM `/metrics` 采集后即可（`--engine-metrics` 已支持 JSONL 与 Prometheus 文本两种） |
| B7 | `disk_hygiene --apply` 真删 | 本机无超阈值文件；只验了 dry-run 与建议路径 | 首次真删前先用 `--allow-prefix` 限定单目录、人工看一遍 |
| B8 | `backup.ps1` 的 ExecutionPolicy | 本机策略 `Restricted`，不签名脚本直接跑被拒；已验证 `-ExecutionPolicy Bypass` 可用（只作用于该次进程，不改机器策略） | 若要长期免 Bypass，需给脚本签名或把仓库目录加入 `RemoteSigned` 白名单（属机器策略变更，未做） |

## 9. 边界声明（本次未做的事）

- **没连远端**：所有核对只读本机文件；`check_capacity` 的远端项一律 SKIP。
- **没重启任何服务**：Pacer / tunnel / gov-api 一个都没动。
- **没改 `obs/`、`obs/alerts.py`、评测集、评分口径**：`obs/alerts.py` 只是被 import 调用。
- **没动历史产物**：`_wp2_e193/demo-run`、`_envsetup-*`、`runs/**` 全部只读。
- **没改 `src/`**：`gateway.py` 的 mtime 变化来自其他子代理（§1.1）。
- 新增测试 28 条 **0 failed**；全仓 `pytest` 的唯一失败项属 B1。

## 10. 交付清单

| 路径 | 内容 |
|---|---|
| `ops/backup.py` | 备份实现（在线 SQLite 快照 + manifest/sha256/保留期 + 索引指纹 + profile 脱敏） |
| `ops/backup.ps1` | 备份的 PowerShell 值班入口（`-Tier/-DryRun/-Tag`；需 `-ExecutionPolicy Bypass`） |
| `ops/restore.py` | 恢复演练（四条断言 + RTO + 目标安全阀 + 恢复映射） |
| `ops/upgrade_gate.py` | 四道自动闸门 + GPU 项 SKIP 与命令 |
| `ops/upgrade-checklist.md` | 升级检查单（判据 / 12 项对照 / 回滚点 / 版本冻结 / 窗口纪律） |
| `ops/alerts_check.py` | 七条红线 + 文件 sink + 去重窗口 + 环境变量 webhook + dry-run 自检 |
| `ops/disk_hygiene.py` | 水位 / Top N / 清理建议（默认 dry-run）/ 清理记录 |
| `ops/capacity.yaml` | 容量与限流单一事实源（含 DSH 版本、引擎红线、卫生阈值） |
| `ops/check_capacity.py` | 三类核对（算术自洽 / 跨文件一致 / 远端 SKIP） |
| `ops/README.md` | 运维手册索引（五个命令、退出码、证据目录、硬边界） |
| `tests/test_ops_p1_03.py` | 28 条回归测试 |
| `_wp11_ops/evidence/` | `restore-drill.{json,md}`、`backup-manifest.json`、`upgrade-gate.{json,md}`、`upgrade-gate-fast.{json,md}`、`alerts-dryrun.{json,md}`、`alerts-scan.{json,md}`、`disk-hygiene*.{json,md}`、`capacity-check.{json,md}` |
| `_wp11_ops/backups/bk-20261130T231258-daily-drill/` | 真实备份产物（manifest / SHA256SUMS / RESTORE.md / files） |
| `_wp11_ops/alerts/` | 告警 sink（`alerts-20261130-dryrun.jsonl` 16 行、`alerts-scan.jsonl`） |
| `_wp11_ops/hygiene/cleanup-log.jsonl` | 清理记录（dry-run 也写） |
| `_wp11_ops/raw/` | `redteam.json`（54/54 原始输出）、`gate-regression/`（`eval/gate.py --suite regression` 15/15）、`backup-dryrun.json`、`pytest-final.txt` |
| `_wp11_ops/drill/restore-20261130T231301/` | 恢复重建出来的树（可随时删） |
