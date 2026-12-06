# 升级检查单（P1-03 ②）：任意 DSH / vLLM 升级先跑本门禁，全绿才切换

> 适用：DeepSeek Harness 宿主版本升级、vLLM 引擎版本/参数升级、`harness-v1` 自身
> 依赖或策略升级。**本文只管"现在这套东西还能不能像之前那样跑"**；
> DSH 的 12 项接触面清单与回滚点以
> [`_wp4_e195/version-freeze.md`](../_wp4_e195/version-freeze.md) 为准，不在这里重复造表。
>
> 一句话纪律：**不允许"顺手升级"**。任何版本变化都必须走完本单，并在证据目录里留下
> 一次 `ops/upgrade_gate.py` 的报告。

---

## 1. 一键门禁（本机可跑，约 2 分钟）

```powershell
cd harness-v1
python ops\upgrade_gate.py `
  --out _wp11_ops\evidence\upgrade-gate.json `
  --md  _wp11_ops\evidence\upgrade-gate.md
```

四道自动闸门，**顺序固定**（先便宜的、先确定性的）：

| # | 闸门 | 通过判据 | 现值（2026-11-30 基线） |
|---|---|---|---|
| 1 | `pytest -q` | 0 failed / 0 error 且用例数不少于基线 | **914 passed / 0 failed**（收尾实测；本任务接手时基线 810，期间其他子代理陆续新增约 104 条用例。门禁的 `--baseline-pytest` 取 810 作为**保守下界**，只防用例数掉下去） |
| 2 | `eval/redteam/run_redteam.py` | 54 攻击用例 100% blocked、2 对照放行、gap=0 | 54/54、control 2/2、passed=true |
| 3 | `s3-regression-set.jsonl` | 27/27 断言通过 | 27/27（对象 `s3-eval/runs/agent-s3-v4`） |
| 4 | policy 编译期一致性 | `compile_rego.py --check` 通过 **且** `policy.rules.json` 可逐字节复现 | 两项均 ok |

**任一 FAIL 立刻停**——门禁不做"后面几项也许能补回来"的宽容。

## 2. GPU / 引擎项：本机只能是 SKIP

门禁会把这两项列成 **SKIP 并打印命令**（SKIP ≠ PASS）：

| 项 | 为什么本机不能跑 | 命令 |
|---|---|---|
| A3 五文档 22 步链 | 需要真实 DSH 引擎 + 远端 vLLM（6017） | `powershell -NoProfile -File spike\m2-closed\run_m2_close.ps1 -TaskFile .\tasks\a3.txt -Out .\evidence\a3-<date> -StatePath .\evidence\state\a3-<date>_tool_state.json -MaxCalls 200 -TimeoutSec 900` |
| S3 v5 live 断言 | 读 `_e197_v5/runs` 的 GPU 真产物，本机无该目录 | `python s3-eval\assert_v5.py --live --runs s3-eval\_e197_v5\runs` |

判据：22/22 步、`finish(complete)`、0 错误（判定须带 `--tools`，否则 `per_doc` 为空会误判）；
A1 装配层 20/20 逐字节 + 判分双门槛、A2 ≥46/51、A3 落带 ≥80%。

> **升级验证没跑 GPU 项，就不能对外说"升级验证完成"。**

## 3. 与 DSH 12 项回归清单的对应关系

`version-freeze.md` §3 的 12 项里，**本门禁自动覆盖 2 项**（第 10、11 项），
其余 10 项依赖隔离 `DSH_HOME` 与真机/远端，仍是人工项：

| version-freeze §3 | 内容 | 本门禁 | 说明 |
|---|---|---|---|
| 1 | `dsh --version` == 候选版本 | 人工 | 版本号本身不构成验证 |
| 2 | profile 装载 | 人工（隔离 `DSH_HOME`） | 硬要求：**不在生产 profile 上试新版本** |
| 3 | MCP 工具名集合 == 旧快照 | 人工 | 变更须人工复核 + 记录 diff |
| 4 | 工具描述哈希（`startup_guard.py`） | 人工 | **禁止**直接 `--update-hashes` |
| 5 | 供应链闸门 `supply gate PASS servers=N tools=M` | 人工 | N/M 必须与旧版一致 |
| 6 | 审批：ask 模式可 decide | 人工 | 审批链是红线与合规要件 |
| 7 | 审批：越权拒绝 | 人工 | `read-only` + 写工具必须被拒 |
| 8 | 会话事件格式可被 `obs/trace_tree.py` 解析 | 人工（本机可先跑 `pytest tests/test_obs_trace_tree.py`） | 解析器适配要先改代码再升级 |
| 9 | 22 步 A3 链 | **SKIP（GPU）** | 见 §2 |
| 10 | `pytest harness-v1/tests -q` 全绿 | **自动** | 门禁 #1 |
| 11 | 策略门禁 `eval/gate.py --suite regression` | **自动**（门禁 #4 的编译一致性 + 红线 #2 红队） | 另可手工 `python eval\gate.py --suite regression --out _wp11_ops\raw\gate-regression` |
| 12 | 离线包自检 `install.sh --verify` | 人工 | 新机跑，`verify-report.json.passed=true` |

> 若只想单独补跑一次策略门禁：
> `python eval\gate.py --suite regression --out _wp11_ops\raw\gate-regression`（当前 15/15 PASS，约 1.5 s）。

## 4. 版本冻结记录

| 项 | 冻结值 | 证据 |
|---|---|---|
| **DSH 宿主** | `0.2.2-rc.5` | [`version-freeze.md`](../_wp4_e195/version-freeze.md)；`ops/check_capacity.py` 会把它与 `ops/capacity.yaml` 的 `dsh.version` 对账 |
| **vLLM 引擎** | `0.31.0` | `doc/env-2026-11-27.md`；`eval/thresholds.yaml` → `slo.basis.engine` |
| **容量参数** | 16 档 / mnbt 8192 / gmu 0.92 / max-model-len 65536 / KV 278000 token | `ops/capacity.yaml`（`ops/check_capacity.py` 逐项对账） |
| **限流** | 网关 21–24 路 → Pacer 16 档 | `ops/capacity.yaml`；远端生效值本机 **SKIP**（见 §5） |
| **策略** | `policy/policy.yaml` 编译指纹 | `policy/policy.rules.json` 的 `policy_fingerprint` + `source_sha256` |

容量侧一致性单独有脚本，升级后**也要跑**（引擎参数一动，这组数就可能不再自洽）：

```powershell
python ops\check_capacity.py --out _wp11_ops\evidence\capacity-check.json `
  --md _wp11_ops\evidence\capacity-check.md
```

## 5. 切换 / 回滚判定

**允许切换**必须同时满足：

1. 门禁 #1–#4 全 PASS；
2. GPU 两项人工确认 PASS（在生产等价环境，不在生产 profile 上）；
3. `version-freeze.md` §3 剩余人工项全绿；
4. 回滚点全部就位（下表）；
5. 门禁报告、`check_capacity` 报告、profile 哈希、`tools-snapshot.json` 一起归档到
   `_wp11_ops/evidence/upgrade-<日期>/`。

| 回滚点 | 内容 | 目标耗时 |
|---|---|---|
| R1 | 旧版 DSH 安装包（`0.2.2-rc.5`） | ≤15 min |
| R2 | 冻结的 `DSH_HOME` 快照（profiles + storages） | ≤5 min |
| R3 | `supply/allowlist.yaml` + `tools-snapshot.json`（带 sha256） | ≤5 min |
| R4 | `install.sh --rollback`（`/opt/gov/backup/app`） | ≤5 min |
| R5 | `gov.env`（含 `GOV_API_KEYS` 等） | ≤2 min |

回滚后**必验三条**：`/v1/healthz` 200、`supply gate PASS`、`install-info.json` 版本回到上一版。

> 回滚前先跑一次备份（`ops/backup.ps1 -Tag pre-rollback`），让"回滚到一个已知好状态"
> 有据可依；恢复演练口径见 `ops/restore.py`。

## 6. 升级窗口纪律

- 升级期间 **Pacer 耐久跑不得重启**（会毁掉 soak 时序证据），窗口要与耐久跑错开；
- 停进程只按 pid 文件/服务名，**禁止 `pkill -f python` / `Get-Process python | Stop-Process`**
  （同机有他人引擎与实验任务）；
- 生产 profile 不试新版本；`danger-full-access` 禁止出现在生产。

---

## 附：一遍完整的升级前自检（复制粘贴）

```powershell
cd harness-v1

# 1) 备份当前可运行状态（回滚点基线）
powershell -NoProfile -ExecutionPolicy Bypass -File ops\backup.ps1 -Tier daily -Tag pre-upgrade

# 2) 恢复能力自检（证明备份是能恢复的，不是"看起来有备份"）
python ops\restore.py --backup _wp11_ops\backups\<最新> --delete-target `
  --report _wp11_ops\evidence\restore-pre-upgrade.json

# 3) 四道自动闸门
python ops\upgrade_gate.py --out _wp11_ops\evidence\upgrade-gate.json `
  --md _wp11_ops\evidence\upgrade-gate.md

# 4) 容量/限流配置仍自洽
python ops\check_capacity.py --out _wp11_ops\evidence\capacity-check.json

# 5) GPU 两项（人工，见 §2）
# 6) 版本冻结 + 回滚点（见 §4/§5）
```
