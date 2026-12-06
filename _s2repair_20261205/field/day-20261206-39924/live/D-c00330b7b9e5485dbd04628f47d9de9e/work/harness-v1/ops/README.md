# `ops/`：可运维五件套（P1-03）

> 出口判据是「**可运维**」：出事时有人知道按哪个键、看哪个数、多久能恢复。
> 这里的每个脚本都遵守同一条纪律——**SKIP ≠ PASS**。没检查过的项一律打 SKIP 并写明原因，
> 绝不因为"没报错"就当绿。

---

## 0. 五个命令（值班手册就记这五行）

```powershell
cd harness-v1

python ops\backup.py                    # ① 备份（带 manifest + sha256）
python ops\restore.py --backup <dir> --delete-target   # ① 恢复演练（只写临时目录）
python ops\upgrade_gate.py              # ② 升级门禁（四道自动闸门）
python ops\alerts_check.py --dry-run    # ③ 红线告警自检（构造假事件验 sink/去重）
python ops\disk_hygiene.py              # ④ 磁盘/日志卫生（默认 dry-run）
python ops\check_capacity.py           # ⑤ 容量/限流一致性核对
```

`ops\backup.ps1` 是 ① 的 PowerShell 薄封装（`-Tier daily|monthly`、`-DryRun`），
给值班用；逻辑都在 `backup.py`，不重复实现。

> 本机执行策略是 `Restricted`，不签名的脚本直接跑会报 `not digitally signed`。
> 用一次性 Bypass（不改机器策略）：
> `powershell -NoProfile -ExecutionPolicy Bypass -File ops\backup.ps1 -DryRun`

---

## 1. 逐件说明

### ① `backup.py` / `backup.ps1` / `restore.py`

对单个产品运行目录做逐版恢复演练时，先停止该目录的写入，再执行以下命令。运行目录快照包含 SQLite 库、审计链、各版正文、会话元数据、事件和原生会话记录。备份与恢复目录须按原始业务材料的访问权限保管。

```powershell
python ops/backup.py --runtime-root <产品运行目录> --dest <新备份目录> --no-prune
python ops/restore.py --backup <含manifest.json的备份目录> --target <全新演练目录>
```

将新实例的 `GOV_SCENARIO_RUN_ROOT` 指向演练目录下的 `runtime`，查询任务及各版详情，逐条核对版本号、来源、会话号和产物哈希。SQLite 快照单库一致；停止写入可保证跨库、正文和会话目录属于同一时点。

| 项 | 说明 |
|---|---|
| 备份范围 | `obs/obs.db`、`obs/obs-dsh.db`；审计链 `runs/web-v1/{audit.jsonl,review_audit.jsonl,journal.ndjson}`；状态库 `runs/web-v1/{state,review,api}.db`、`controlplane/state/state.db`；语料 `s3-eval/{s3-eval-set-v2,s3-regression-set}.jsonl` + `corpus-combined.jsonl`；**索引只存指纹**（`corpus/index-inventory.json`）；配置（policy / thresholds / budgets / systemd / capacity）；`DSH_HOME` 的 profiles 快照（敏感值脱敏） |
| SQLite 怎么备 | `sqlite3.Connection.backup()` 在线备份（源以 `mode=ro` 打开）。**不裸拷 `.db`**：WAL 模式下裸拷会丢未 checkpoint 的事务、可能拷到撕裂页 |
| 产物 | `_wp11_ops/backups/bk-<ts>-<tier>/`：`manifest.json`（逐文件 sha256 + 表行数 + 链登记 + 保留期）、`SHA256SUMS`、`RESTORE.md`、`files/...` |
| 保留期 | `--tier daily` 默认 7 天、`--tier monthly` 默认 30 天；`prune_old()` 只删同 tier 且目录名时间戳过期的目录 |
| 恢复 | `restore.py` 只写 `--target`（必须在 `_wp11_ops/` 或系统临时目录下），四条断言：逐文件 sha256、SQLite `quick_check=ok`、逐表行数、审计链 `verify_chain()`；同时记录 **RTO**（拷贝+建库）与断言耗时 |
| 安全阀 | `_assert_safe_target()` 拒绝写进 `obs/ runs/ policy/ src/ ...`；目标已存在必须显式 `--delete-target` |

```powershell
# 一次完整演练
python ops\backup.py --tier daily --tag drill --out _wp11_ops\evidence\backup-manifest.json
python ops\restore.py --backup _wp11_ops\backups\bk-<ts>-daily-drill --delete-target `
  --report _wp11_ops\evidence\restore-drill.json --md _wp11_ops\evidence\restore-drill.md
```

### ② `upgrade_gate.py` + `upgrade-checklist.md`

四道自动闸门（顺序固定，任一 FAIL 即停）：`pytest -q` → `eval/redteam` →
`s3-regression-set.jsonl` 27 条 → policy 编译期一致性（`compile_rego --check`
+ `compile_json` 逐字节复现）。GPU 项（A3 22 步链、v5 live）**只 SKIP 并给命令**。

```powershell
python ops\upgrade_gate.py --out _wp11_ops\evidence\upgrade-gate.json `
  --md _wp11_ops\evidence\upgrade-gate.md
```

完整升级流程（12 项人工对照、回滚点 R1–R5、版本冻结）见
[`upgrade-checklist.md`](upgrade-checklist.md)，底层基线见
[`_wp4_e195/version-freeze.md`](../_wp4_e195/version-freeze.md)。

### ③ `alerts_check.py`

七条红线 → 一个 JSONL 文件 sink +（可选）环境变量指定的 webhook。

- 可观测三条：直接调 `obs/alerts.py`（判据一字未改）；
- 引擎四条：`waiting_sustained` / `preemption_growth` / `kv_cache_saturation` / `ttft_p95`；
  阈值唯一来源 `ops/capacity.yaml` 的 `alerts:` 段；
- **去重窗口** 默认 300 s：窗口内重复仍然落盘（`suppressed=true`、`occurrences` 累加），
  只是不再外发——"发生了 500 次"不能因为去重变成"发生过 1 次"；
- webhook 只读 `OPS_ALERT_WEBHOOK` / `OPS_ALERT_WEBHOOK_TOKEN`，**代码与证据里没有真实地址/密钥**，
  落盘只记 `env_present` 与 host 的 sha256 前 8 位。

```powershell
# 自检（不需要引擎、不连远端）：构造 7 条假事件 → 落盘 → 同窗口重复 → 断言去重
python ops\alerts_check.py --dry-run --out _wp11_ops\evidence\alerts-dryrun.json

# 实扫（用现场采到的 running/waiting 当引擎样本）
python ops\alerts_check.py --db obs\obs-dsh.db --run-dir runs\e2e\d3-verify-lead `
  --latency-meta eval\latency --sink _wp11_ops\alerts\alerts-scan.jsonl
```

> 注意 `verify_chain` 的陷阱：`obs/alerts.py` 在两条链都缺文件时**顶层 `ok` 仍是 True**，
> 只在 `evidence.chains[i].skipped` 里标注。`alerts_check.alert_skipped()` 专门把它翻译成 SKIP。

### ④ `disk_hygiene.py`

水位（`disk_warn_pct` 80 / `disk_crit_pct` 90）、`runs/` 总量与陈旧 Top N、
日志 Top N 与超大文件、可回收体积、**可直接粘贴的清理建议**。默认 dry-run；
真删必须 `--apply --allow-prefix <前缀> --yes` 三者齐备。
受保护前缀（`obs/ policy/ src/ tests/ _wp2_e193/ _envsetup-* ...`）永不删。
清理记录写 `_wp11_ops/hygiene/cleanup-log.jsonl`（dry-run 也写，`dry_run=true`）。

```powershell
python ops\disk_hygiene.py --out _wp11_ops\evidence\disk-hygiene.json
python ops\disk_hygiene.py --stale-days 0 --md _wp11_ops\evidence\disk-hygiene-stale-demo.md
```

### ⑤ `capacity.yaml` + `check_capacity.py`

`capacity.yaml` = 生产意图值（16 档 / mnbt 8192 / gmu 0.92 / max-model-len 65536 /
KV 278000 token / Pacer 全套 / 网关 21–24 路 / 引擎红线阈值 / 卫生阈值 / DSH 0.2.2-rc.5）。
`check_capacity.py` 做三类核对，**结论词分开**：

| 类 | 结论 | 内容 |
|---|---|---|
| 算术自洽 | PASS/FAIL | 21–24 > 16、`mnbt ≥ seqs×256`、`KV ≥ seqs×mnbt`、`pacer.max_in_flight == seqs`、`pacer.kv_high == alerts.kv_cache_high`、`ttft 告警 > SLO p95` … |
| 跨文件一致 | PASS/FAIL/SKIP | vs `doc/env-2026-11-27.md`、`_wp9_a2/state/*/pacer-service.log`、`_wp4_e195/version-freeze.md`、`eval/thresholds.yaml`、`deploy/systemd/gov-api.service` |
| 远端生效值 | **只 SKIP** | E106/E126 定的 21–24 是否真在网关生效——本机不连远端 |

```powershell
python ops\check_capacity.py --out _wp11_ops\evidence\capacity-check.json `
  --md _wp11_ops\evidence\capacity-check.md
```

---

## 2. 退出码约定

| 码 | 含义 |
|---|---|
| 0 | PASS（**允许含 SKIP**，但 SKIP 会在输出里逐条写明原因） |
| 1 | 有 FAIL（门禁红、断言不过、水位过红线） |
| 2 | 前置条件不满足（文件缺失、目标路径不安全、`--apply` 缺 `--yes`/`--allow-prefix`） |

## 3. 证据目录约定

| 路径 | 内容 |
|---|---|
| `_wp11_ops/backups/` | 备份目录（`bk-<ts>-<tier>`，可整体拷走） |
| `_wp11_ops/drill/` | 恢复演练目标（临时，可随时删） |
| `_wp11_ops/evidence/` | 报告（`restore-drill.*`、`upgrade-gate.*`、`alerts-*.json`、`disk-hygiene.*`、`capacity-check.*`） |
| `_wp11_ops/alerts/` | 告警 sink（`alerts-<date>.jsonl`） |
| `_wp11_ops/hygiene/` | 清理记录（`cleanup-log.jsonl`） |
| `_wp11_ops/raw/` | 原始命令输出（gate / redteam 的 JSON 原文） |

## 4. 硬边界

- **不连远端、不重启服务**：`check_capacity` 只读本地镜像；GPU 两项一律 SKIP + 给命令。
- **不覆盖生产**：`restore.py` 只写演练目录；`disk_hygiene.py` 默认 dry-run 且带受保护前缀。
- **不改既有语义**：`obs/alerts.py`、`obs/store.py`、评测集与评分器只被调用，不被修改。
- **不动** `_wp2_e193/demo-run`、`_envsetup-*`、任何历史 run 产物。

## 5. 回归测试

```powershell
python -m pytest tests\test_ops_p1_03.py -q     # 本目录的 28 条测试
```

覆盖：备份 manifest/sha256/行数、恢复往返与篡改检测、目标路径安全阀、去重窗口与
occurrences 累加、引擎红线（含"字段缺失 → 该条 SKIP"）、受保护前缀、清理记录格式、
容量自洽与坏配置捕获、策略编译门禁、S3 回归 27 条。
