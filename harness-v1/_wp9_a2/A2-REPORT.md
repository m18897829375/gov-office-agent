# A2 工程收尾报告（`_wp9_a2/`）

日期：2026-11-30 · 执行：a2-engineering（builder 子代理）· 约束遵守：未改 `_wp2_e193/demo-run`、
未改任何断言、未新建评测集、未引用已删 eval-v1、未申请权限提升、未动生产端口 6017/6020。

## 0. 总表

| # | 事项 | 状态 | 一句话 |
|---|---|---|---|
| ① | L1/L2 插件审计恢复 | **离线部分 PASS** / GPU 待跑 | 插件一直是挂上的；真因是审计路径是相对路径（子进程 cwd 是仓库父目录）→ `ENOENT` 被插件 `catch{}` 吞掉。已修 + 已加"写失败必出声" + 离线冒烟双向验证 |
| ② | S1 标题归一 | **PASS** | 复用 `validators.validate_s1().answer_md`，`assemble=false` 原样；2 条新测试 + 全量 pytest 0 failed |
| ③ | 服务化（隧道 + Pacer 看护） | **PASS** | `_wp9_a2/service.ps1`（先隧道后 Pacer、崩溃自拉起、只按 pid 杀）；6018/6021 实测杀隧道 4 s 自愈、杀 Pacer 2 s 自愈；生产 6017 全程未动 |

全量回归：**810 passed / 0 failed / 0 skipped**（`_wp9_a2/logs/pytest-full2.log`）。
基线是 WP8 的 776 passed / 15 skipped；增量里**属于本卡的是 3 条**（2 条 S1 + 1 条审计路径回归），
其余增量与 skip 归零来自并行包（`obs/ingest.py`、`obs/store.py`、`scenarios/artifacts.py`、
`scenarios/ai_marking.py`、`obs/pii.py` 在 21:39–21:43 被同时修改）。

## 1. ① L1/L2 插件审计恢复

完整分析见 **`_wp9_a2/PLUGIN-GAP.md`**。摘要：

- **不是"没激活"**：`--dump-config` 里 `gov-pre-execute` / `gov-approval` 两条都在（且是最后插的）；
  `python dsh/setup_home.py --check` 全 `unchanged`；两个 ESM 包 `import` 干净；离线挂载冒烟能写出
  `plugin-mounted`。→ **profile / setup_home 一行都不用改**（改了反而是错方向）。
- **真因**：`DSHGenerator.run_dir` 原样保存了相对的 `--out`，于是
  `GOV_EXEC_AUDIT_PATH=runs\e2e\e199-dsh\…\exec-audit.ndjson`；DSH 子进程 cwd 是
  `C:\Users\ASUS\Desktop\agent开发项目`（`run_task.DEFAULT_CWD`）→ 目录不存在 →
  `fs.appendFileSync` ENOENT → 插件 `catch {}` 静默吞掉。
  佐证：E199 `meta.json` 的 `run_dir` 是相对路径，11-27 跑通的 `chk-dsh-01`/`d3-dsh-001` 是绝对路径；
  两次 run 的 `env_keys` 完全一致，只有值的形态不同。
- **修复**（diff：`_wp9_a2/patch.diff`，+235/−7）：
  `scenarios/dsh_generator.py` → `Path(run_dir).resolve()`；
  两个插件 → 审计写失败打一行 `console.error`（仍不抛）；
  `tests/test_dsh_generator.py` → 新增回归测试；`setup_home.py` 已重跑把插件同步进 home。
- **离线验证（不需要 GPU）**：
  - 正向 `smoke_mount.ps1` → `exec-audit.ndjson` / `approval-audit.ndjson` 双双 `PRESENT`（各含
    `plugin-mounted`）；
  - 负向 `-BadAuditDir` → 恰好两行
    `[gov/pre-execute|gov/approval] audit write failed (…): ENOENT …`，把 E199 的静默失败变成可观测。
  - 插件自带 JS 测试：pre-execute **76 passed**、approval **18 passed**、shared OK。

## 2. ② S1 标题归一

改 `mcp/business_server.py`：新增 `_s1_titled()`，**只复用** `validators.validate_s1(...)["answer_md"]`
（`# 政策法规问答` + 正文 + 引用清单），不复制第二套规则；接在 `biz_draft_write` 与
`biz_revision_revise` 两个写入口（与 S2 的 `_s2_assembled` 同一位置、同一模式）。

行为：
- `assemble=true` 且 content 不以 `#` 开头 → 用 `answer_md` 归一后落库；
- 已带 `#` → 原样（不重复加标题）；
- `assemble=false` → 原样（与 S2 同口径）；
- 拿不到结构化 `output`（且 content 不是 JSON）/ 拿不到任务 input / 归一异常 → 原样 + `[gov-business] WARN`，
  绝不伪造标题或引用。

测试（`tests/test_business_mcp.py`，2 条）：
`test_s1_draft_write_adds_heading_when_missing`（首行 `# 政策法规问答`，且只出现 1 次）、
`test_s1_draft_write_keeps_existing_heading`（已带标题不改 + `assemble=false` 原样）。

## 3. ③ 服务化（Windows 侧隧道 + Pacer）

件：`_wp9_a2/service.ps1`（`-Action start|stop|status|run`）；说明与 systemd 对应关系见
**`_wp9_a2/SERVICE-RUNBOOK.md`**；实测日志 `_wp9_a2/evidence-service-recovery-6018.log`。

- 启动顺序：**隧道（等本地端口 Listen）→ Pacer（等 `/healthz` 200）**；
- 自愈：隧道掉 → 重拉隧道（Pacer 存活时不动 Pacer）；Pacer 掉/不健康 → 只重拉 Pacer；
- 纪律：**只 kill 自己 pid 文件里的进程**（不 `pkill`、不按名字），与 `_wp4_e195/watchdog/gov-watchdog.sh` 同口径；
- 实测（**在 6018/6021 上，不碰 6017**）：起栈 6 s；杀隧道 **4 s** 自愈；杀 Pacer **2 s** 自愈；
  收尾 `stop` 干净，生产 `6017→ssh 36392`、`6020→pacer 39332` 全程未动。
- 已知边界：`-Action start` 的 WMI 脱离启动在本机失败（子进程秒退 `Access is denied.`），
  脚本自动回落 `Start-Process` 并打印 `mode=`；**回落版与启动它的窗口同生死**，真自启需要
  `schtasks`/服务（本卡未做，属系统状态变更）。切 6017 的步骤写在 runbook §4，未执行。

## 4. 需要 GPU 才能验的条目（等 lead 放行）

1. 重跑 `run_e2e.py --engine dsh`（绝对 `--out`），确认 `exec-audit.ndjson` 与 `approval-audit.ndjson`
   **都生成**，且 5 条 D3 断言仍 PASS。
2. `obs/ingest.py` 能从 exec-audit 拿到真实 `session_id`/`call_id`（join 更硬，`heuristic=0` 仍保持）。
3. `check_obs` 的 `kind[approval]` 从 0 → ≥1。
   **口径要诚实**：策略里 3 个业务写工具是 `allow`，**不会**产生审批请求，approval span 来自
   7 条 `plugin-mounted`（`name=l2`、`unattributed=true`），与 11-27 跑通的 run 同形态。
   要"真审批决策"span 必须另开 `require_approval` 场景——不在本卡，且不允许为了绿灯改策略。
4. `check_obs --require-links` 由 FAIL → PASS（唯一 FAIL 就是 3）。
5. `_wp8_e199/check_readability.py`：S1 的 draft/final 首行由"正文"变成 `# 政策法规问答`
   （② 的端到端确认）。

## 5. 复核命令

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1; $env:PYTHONPATH='src'

# ① 离线：部署无漂移 + 插件挂载冒烟（正向 PRESENT / 负向出声）
python dsh\setup_home.py --check
powershell -NoProfile -File _wp9_a2\smoke_mount.ps1
powershell -NoProfile -File _wp9_a2\smoke_mount.ps1 -BadAuditDir

# ② 全量回归 + 本卡新增
python -m pytest -q
python -m pytest tests/test_business_mcp.py tests/test_dsh_generator.py -q

# ③ 服务化（测试实例 6018/6021，不碰生产）
powershell -NoProfile -File _wp9_a2\service.ps1 -Action start -TunnelPort 6018 -PacerPort 6021
powershell -NoProfile -File _wp9_a2\service.ps1 -Action status -TunnelPort 6018 -PacerPort 6021
Get-Content _wp9_a2\state\6018-6021\supervisor.log
powershell -NoProfile -File _wp9_a2\service.ps1 -Action stop -TunnelPort 6018 -PacerPort 6021
```

## 6. 交付物清单

| 文件 | 内容 |
|---|---|
| `_wp9_a2/A2-REPORT.md` | 本报告（PASS/FAIL 表、GPU 待验清单、复核命令） |
| `_wp9_a2/PLUGIN-GAP.md` | ① 缺口定位全过程（5 层排查 + 真因 + 修法 + 复核） |
| `_wp9_a2/SERVICE-RUNBOOK.md` | ③ runbook：与 e195 systemd 单元对应 + 实测 + 切 6017 步骤 + 边界 |
| `_wp9_a2/patch.diff` | 6 个文件的完整 unified diff（+235/−7） |
| `_wp9_a2/service.ps1` | 托管脚本（start/stop/status/run，先隧道后 Pacer，崩溃自拉起） |
| `_wp9_a2/smoke_mount.ps1` | 免 GPU 的插件挂载冒烟（正向 + `-BadAuditDir` 负向） |
| `_wp9_a2/evidence-service-recovery-6018.log` | ③ 两轮实测时间线原文 |
| `_wp9_a2/evidence-service-status-6018.json` | ③ 收尾 status（tunnel/pacer/supervisor 三真） |
| `_wp9_a2/logs/pytest-full2.log` | 810 passed / 0 failed |
| `_wp9_a2/logs/pytest-full.log` | 第一次全量（785 passed，与并行包交叠时的中间态） |
| `_wp9_a2/backup/*.bak` | 改前备份（6 个文件，时间戳 20261130-214020） |
| `_wp9_a2/smoke/home/` | 冒烟用 profile 副本（baseURL 指死端口 6099，与生产隔离） |
| `_wp9_a2/state/6018-6021/` | 服务实例状态目录（pid/日志/status.json；已 stop） |

## 7. 未做 / 边界

- 没跑 GPU e2e（等 lead 放行）；therefore ① 的"审计文件真的生成 + check_obs 转 PASS"仍未实测。
- 没给隧道/Pacer 做开机自启（`schtasks`/服务注册属系统状态变更，超出本卡）。
- `dsh/README.md` §9 关于 `--dump-config` 静默的说法已实测为**误**（真正原因是 cli 路径没加引号），
  README 未改（历史文档，本卡不动），结论写在 `PLUGIN-GAP.md` §2。
