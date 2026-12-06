# gates/ 目录归并记录（2026-11-30）

> 性质：门禁交付物的存放位置整理，不改变任何判定语义。
> 触发：四份门禁材料由不同子代理产出，落到了**两个** `gates/` 目录，导致 `tracker.csv` 里 G5/G8 的证据链接不可达。

## 1. 问题

| 门禁 | 原落点 | 结果 |
|---|---|---|
| G4 | `compliance-v1/startup-package-20261130/gates/` | tracker 链接可达 |
| G7 | 同上 | 可达 |
| **G5** | **项目根** `agent开发项目/gates/` | tracker 里的 `gates/G5-…` 相对包目录解析 → **断链** |
| **G8** | **项目根** `agent开发项目/gates/` | 同上，`gates/G8-…` 与 `gates/G8-evidence/` 全断 |

## 2. 处置

1. 把项目根 `gates/` 下的 `g5/`、`G8-evidence/`、`G5-日志合规抽样报告.md`、`G8-应急预案.md`、`G8-演练记录.md`、`G8-整改台账.csv` **整体复制**进 `compliance-v1/startup-package-20261130/gates/`；四份材料现在与 G4/G7 同目录，tracker 链接全部可达（我已逐条 `Test-Path` 验证）。
2. **修复两处路径解析**（归并后按层数硬推会失效）：
   - `G8-evidence/scripts/drill-env.ps1`：项目根改为「向上找含 `harness-v1` 的目录」；
   - `G8-evidence/scripts/drill2-audit-tamper.py`：同上（`REPO` 向上搜索）。
   两处都保留原失败兜底（找不到就抛错），不静默降级。
3. **三套演练重跑确认归并后仍可复现**：
   - drill1 崩溃自拉起 **3/3**（5.5 / 5.0 / 5.0 s，净 4.3 / 3.7 / 3.7 s）
   - drill2 审计链篡改检测 **3/3**（`(False,3)` / `(False,99)` / `(False,5)`，`verdict=PASS`）
   - drill3 隧道恢复 **2/2**（6.1 / 6.1 s，净 3.8 / 3.8 s）
4. `SHA256SUMS.txt` 按归并后位置**重算**（44 行，覆盖 3 份文档 + `G8-evidence/` 全部文件，路径相对本 `gates/` 目录），核验 **0 failures**。
5. 项目根 `gates/` 已改名归档为 `_gates-merged-root-20261130/`；`_g8_evidence_mirror/` 保留作第二副本。**原目录未删除**，可回溯。

## 3. 复核命令

```powershell
# 从 compliance-v1/startup-package-20261130 目录执行
python compliance_gate.py --tracker tracker.csv                      # complete=8/8 problems=0 GREEN
foreach ($p in 'gates/G5-日志合规抽样报告.md','gates/G8-应急预案.md','gates/G8-演练记录.md','gates/G8-整改台账.csv','gates/G8-evidence') { "$p => $(Test-Path $p)" }

# G5 抽样（归并后）
python gates\g5\sample_logs.py --db gates\g5\evidence\obs-gate.db --db gates\g5\evidence\obs-dsh-gate.db --n 100 --seed lead-20261130 --label lead --out-dir gates\g5\out

# G8 演练（归并后）
powershell -NoProfile -ExecutionPolicy Bypass -File gates\G8-evidence\scripts\run-drill1-crash-selfrestart.ps1 -Tag recheck
python gates\G8-evidence\scripts\drill2-audit-tamper.py
powershell -NoProfile -ExecutionPolicy Bypass -File gates\G8-evidence\scripts\run-drill3-tunnel-recovery.ps1

# 校验和
Get-Content gates\SHA256SUMS.txt | Select-Object -Skip 3 | ForEach-Object { $h=$_.Substring(0,64); $p=$_.Substring(66); if ((Get-FileHash $p -Algorithm SHA256).Hash.ToLower() -ne $h) { "MISMATCH $p" } }
```

## 4. 注意

- 门禁状态**没有任何一条被改成 PASS**：G4/G5/G7/G8 仍为 `OPEN`，备注统一是「材料就绪、待签字」（G5 另有留存期不满足、G8 另有整改项未闭环）。
- `SHA256SUMS.txt` 只覆盖 G8 交付物与演练证据；G5 的 100 条抽样明细由 `gates/g5/out/` 自带、G4/G7 由各自报告自带，未并入本清单。
- 归并后 `tracker.csv` 的「证据链接」基准目录 = `compliance-v1/startup-package-20261130/`（与 G4/G7 一致）。
