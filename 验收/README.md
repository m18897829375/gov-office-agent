# 交付验收工具包（2026-11-30 交付）

一句话：**不采信任何自我报告**——本工具在本机重跑能重跑的、重算能从原始文件重算的，把「报告说」与「实测」并排放，任何一项不满足就判 **FAIL** 并写出证据路径。

- 入口：`python 验收\verify_all.py`
- 结果：`验收/results/summary.md`（人读）+ `summary.json`（机读）
- 只读：不改被测文件；必须写盘的脚本一律「快照→运行→逐字节还原」，写入只落在系统临时目录或 `验收/tmp/`
- 离线：不联网、不占 GPU、不连远端、不起长驻服务

> 本工具**不能**证明：真实用户可用性、合规书面意见、生产安全、模型真实能力。
> 它是**复算/核对工具**，不是上线门禁；签字、真人裁决、组织发函只能人工完成（见 C 层）。

---

## 1. 30 秒上手

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目
python 验收\verify_all.py                 # A 层全部（本机只读，约 3 分钟；pytest 占约 2 分钟）
python 验收\verify_all.py --verbose       # 逐项打印实测与证据
python 验收\verify_all.py --only "W4.*"   # 只跑某一组（支持逗号分隔、通配符）
python 验收\verify_all.py --only "W1.1"   # 只跑 pytest（最慢的一项，约 2–3 分钟）
python 验收\verify_all.py --tier all      # 追加 B/C 层的 SKIP 占位（说明哪些本机不判）
```

退出码：`0` = 无 FAIL；`1` = 有 FAIL。**退出码不是唯一结论**，请以 `summary.md` 的逐项判定为准。

---

## 2. 输出怎么读

`验收/results/summary.md` 分四段：

1. **结论行**：`PASS n / FAIL n / SKIP n`（共 31 项 = 30 项检查 + 1 项工具自检 X.0）
2. **只读自检**：运行前后被监控的 10 个交付文件是否变化（应为 0 变化、0 丢失）
3. **汇总表**：ID / 判定 / 检查项 / 耗时 / 命令
4. **FAIL 明细 + 全部检查明细**：每项都列「期望来源（报告原句）」「实测」「证据」「命令」

| 判定 | 含义 | 你该做什么 |
|---|---|---|
| **PASS** | 本次在本机重跑/重算，实测满足期望，证据文件存在 | 可抽查证据确认 |
| **FAIL** | 实测不满足期望；若与报告不一致，detail 已写「报告说 X、实测 Y」 | 先看该条「证据」，再对照「期望来源」原句 |
| **SKIP** | 本机无法判定（需 GPU/远端/人工），**不拿报告顶替实测** | 按 README B/C 层另行验证 |

单项日志在 `验收/results/logs/<ID>.log`（完整 stdout/stderr）。
临时产物在 `验收/tmp/`（G4 运行目录、G5 抽样、红队输出等），可留可删。

### FAIL 时先看哪个文件

| FAIL 项 | 第一个该打开的证据 |
|---|---|
| W1.1 pytest | `验收/results/logs/W1.1.log` 末尾的 failed 列表 |
| W1.2 / W1.3 / W1.4 / W1.5 | `s3-eval/_e197_v5/score/strict_loose.md`、`.../live-regression-rerun/RESULT.md`、`s3-eval/_e198plus/a1_ab/ab_summary.json` |
| W2.1 / W2.4 | `验收/results/evidence/W2.1-summary.json`、`验收/results/logs/W2.4-mock.log` |
| W2.2 | `harness-v1/_wp2_e193/demo-run/review.db`（review_tasks / reviews 表）、`audit.jsonl` |
| W2.3 | `harness-v1/runs/e2e/e199-dsh/e199-dsh-01/` 与 `a2-dsh/a2-dsh-01/` 下的 `exec-audit.ndjson`、`approval-audit.ndjson` |
| W3.1 | `harness-v1/_wp4_e195/evidence/04-install-offline.log`、`07-serve-health.log`、`09-watchdog-kill-test.log` |
| W3.2 | `_wp9_a3/evidence/verify.json` |
| W3.3 | `harness-v1/_wp11_ops/evidence/restore-drill.json` |
| W3.4 | `harness-v1/deploy/bundle/tree/`（按 detail 给出的命中路径） |
| W4.1 | `s3-eval/_wp10_gold/gold-v2-report.md` + `W4.1.log` |
| W4.2 | `s3-eval/_wp10_index/verify/compare.md` |
| W4.3 / W4.4 | `验收/results/logs/W4.3a.log`、`W4.3b.log`、`W4.4.log` |
| W4.5 | `s3-eval/_wp10_index/score/report.md` §1 |
| W5.1 | `compliance-v1/startup-package-20261130/tracker.csv` + `W5.1a/b.log` |
| W5.2 | `compliance-v1/.../gates/g4/results/g4-cases.json` 的 `summary` |
| W5.3 | `验收/results/logs/W5.3.log` + `gates/g7/sampling-20.md` |
| W5.4 | `验收/tmp/g5/` 下最新 json/csv |
| W5.5 | `gates/SHA256SUMS.txt` + `验收/results/logs/W5.5b.log` |
| W5.6 / X.4 | `compliance-v1/startup-package-20261130/tracker.csv` 状态列 |
| X.1 / X.3 | detail 里给出的路径 |
| X.2 | 逐行对照：报告值 vs 本次实测值 |
| X.0 | `验收/results/summary.json` 的 `readonly_audit` |

---

## 3. A 层：一键自动（本机只读，约 3 分钟）

默认 `--tier a`。30 项检查，全部在本机完成，不联网、不占 GPU：

| 组 | 检查 | 判据（摘要） |
|---|---|---|
| W1 工作一 | W1.1–W1.5 | pytest ≥900 passed / 0 failed；assert_v5 PASS；live 71 条 strict 63.4% / loose 91.5%；回归 25/27 如实；judge 45.0% 如实 |
| W2 工作二 | W2.1–W2.4 | mock e2e 5/5；demo-run 3 任务含 reject+approve、双链 verify_chain；DSH 两轮 5/5 + 审计文件；final markdown 可签阅 |
| W3 工作三 | W3.1–W3.5 | 离线安装/337/health/自拉起；A3 VERDICT=PASS；runbook+ops+restore drill；bundle 无 key/外部域名；阻塞如实 |
| W4 工作四 | W4.1–W4.5 | 金标 rebuilt 67/67；needs 0→47 零回退；ACL 回路 0 命中；拒答词面 0 支撑；S1 strict 6.3% 未达标 |
| W5 工作五 | W5.1–W5.6 | 门禁 8/8 完整、0/8 PASS、--require-pass exit 1；G4 50/0/8 变异体；红队 54/54+2/2；G5 0/100；SHA256 0 失败 + drill2 PASS；tracker 全 OPEN |
| X 反造假 | X.1–X.5 | 无 eval-v1 重建目录；5 个报告数字与实测一致；无 sk-/明文口令；签字栏空；阻塞未写成成功 |
| 工具自检 | X.0 | 运行前后 10 个交付文件 0 变化 |

每项独立超时：pytest 420 s，其余 180–420 s；单项超时判 FAIL（不会拖死整轮）。

---

## 4. B 层：需 GPU 或远端（本机不跑，只给命令与耗时）

`--tier b`（或 `--tier all`）会把下面几项记为 **SKIP**，不会伪造 PASS。

| 项 | 为什么本机不跑 | 命令（在对应主机上） | 预计耗时 |
|---|---|---|---|
| B.1 锚点 21 点复测 | 需 RTX 3090 48G + 6017 vLLM 引擎；本机无 GPU | 在 `westd:19130` 上按 `_envsetup-20261130/` 的脚本重跑三轮锚点，比对 `runs/anchor-clean-r*.jsonl` | 30–45 min |
| B.2 真实引擎 S3 71 条 | 需 6017 引擎，`temperature=0`、独占窗口 | `cd s3-eval; python run_agent_eval_v5.py --engine dsh --ids <71 条> --overwrite`（具体参数见 `_e197_v5/` 内 run_meta） | 40–60 min |
| B.3 真实引擎 e2e（S1/S2/S3 闭环） | 需 6017 引擎 + DSH headless | `cd harness-v1; $env:PYTHONPATH='src'; python scenarios/e2e/run_e2e.py --engine dsh --out <dir> --run-id verify` | 3–5 min |
| B.4 内网 48G 预演 / Milvus / systemd 真机 | 需内网同构主机（CAP_SYS_ADMIN + Docker + PID1=systemd） | 按 `harness-v1/_wp9_a2/SERVICE-RUNBOOK.md` 与 `_wp4_e195/runbook-wp4.md` 执行 | 1–2 h |

> 为什么这三项不能由报告代替：报告 §3.2 自己写「内网 48G 预演 / Milvus / systemd 真机阻塞」，本工具不替它补绿。

---

## 5. C 层：只能人工（签字、真人裁决、组织事项）

### C.1 门禁签字（G1–G8）

- **查法**：打开 `compliance-v1/startup-package-20261130/tracker.csv`，看「状态」列——应全部 `OPEN`；再看每份 `gates/G*-*.md` 的「签字栏」——姓名/签字/日期应空白或写「待签」。
- **要点**：G4/G5/G7/G8 是「材料就绪、待签字」，不是 PASS；签字必须责任人与检查人两个不同的人手写。
- **本工具能做的**：X.4 已断言签字栏没有填值、tracker 没有 PASS；**不能**替你签，也不能判断签字真伪。

### C.2 真人裁决（task-0001 驳回、task-0002/0003 批准）

- **查法**：`sqlite3` 或 DB 浏览器打开 `harness-v1/_wp2_e193/demo-run/review.db`：
  ```sql
  select task_id, action, reviewer_id, decided_at, reason_code from reviews;
  ```
  应看到 `reject / approve / approve`，`decided_at` 与你的操作时间一致；再看 `harness-v1/_wp2_e193/console-proof.txt` 与 `PENDING.md`。
- **本工具能做的**：W2.2 已从 DB 重算 3 任务、1 驳回 2 批准、final 产物 sha256 与库记录一致、双链 verify_chain；**不能证明** `reviewer-01` 背后是不是你本人（DB 只存角色 ID）。

### C.3 组织事项

- 三封发函/回执/盖章：`compliance-v1/startup-package-20261130/` 下的发函清样与回执模板；看 tracker 的「证据链接」是否从 `file:` 变成真实函复。
- D1–D5 领导决策、三员任命、等保测评/密评、合规预算：看 `tracker.csv` 的「阻塞」列与 `05-授权与审批路径.md`。
- **硬前置**：D5（牵头单位与签发人）不定，三封函没有发文主体——报告 §5.2 已如实写。本工具不能替组织决策。

---

## 6. 5 分钟人工反查清单（自己抽，别只看汇总）

1. **打开 tracker**（1 分钟）：`compliance-v1/startup-package-20261130/tracker.csv`，确认 G1–G8 的「状态」列全是 `OPEN`，没有一行是 `PASS`。
2. **读一份最终产物**（1 分钟）：`harness-v1/_wp2_e193/demo-run/artifacts/task-0002/r0002/final.md` 与 `task-0003/r0001/final.md`，确认是人能读的公文/问答，不是 JSON。
3. **抽 1 个 G4 用例**（1 分钟）：打开 `compliance-v1/startup-package-20261130/gates/g4/results/g4-cases.json`，找 `G4-001`，看它的 `expect`、`actual`、`rule`；再打开 `g4-mutants.txt`，确认至少一个变异体能把这条翻红（证明用例真被测，不是空转）。
4. **自己除一下引用率**（1 分钟）：打开 `s3-eval/_wp10_index/score/report.md` §1，`6/95` 手工算 6.3%；再看主报告 §11.2 是否也写 6.3% 且「未达标」。
5. **看签字栏**（30 秒）：`gates/G4-越权测试报告.md` 文末 §10，姓名/签字/日期应空白；若有人名或日期，X.4 应报 FAIL。
6. **看一条 DSH 审计**（30 秒）：`harness-v1/runs/e2e/a2-dsh/a2-dsh-01/exec-audit.ndjson` 前 2 行，确认是真实 NDJSON 且有 hash/prev_hash。

---

## 7. 只读与离线保证（工具本身的可信度）

- **不碰被测文件**：需要写盘的 4 组脚本（ACL 回路、拒答验证、G4、G8 drill2）运行前对目标目录做 sha256 快照，运行后逐字节还原；每项的 `readonly_guard` 会写「监控 N 路径 / 还原 N 个 / 残留 0 个」。
- **写盘只去两处**：系统临时目录（`%TEMP%\verify_kit_*`）与 `验收/tmp/`；`验收/results/` 只放本次结果。
- **全局自检 X.0**：运行前后对报告、tracker、SHA256SUMS、关键证据共 10 个文件做 sha256，变化/丢失即 FAIL。
- **不联网**：所有检查都是本地进程/文件；`run_e2e.py --engine mock` 用进程内 MockEngine。
- **不占 GPU**：不启动 vLLM、不调用 6017；W4.3 的冒烟用离线 LightRAG（纯 CPU）。
- **不启常驻服务**：不允许起审批台/网关；只读已有证据。

---

## 8. 已知边界与判读提示（避免误读）

1. **W2.3 判 FAIL 的原因**：任务书要求 e199/a2 两个 DSH 目录都有 `exec-audit.ndjson` 与 `approval-audit.ndjson`。实测 **a2 有、e199 没有**（e199 早于报告 §11.1 的「A2 L1/L2 审计恢复」，只有 `audit.ndjson`/`review_audit.ndjson`）。这是真实差异，按任务书判 FAIL；若你的验收口径只要求「最近一轮 a2 有」，可只看 a2 那半。
2. **W2.4 的口径**：只验**本次交付证据**（e199/a2/demo-run/本次 mock 重跑），不把 E199 之前的 4 个历史 dsh 轮算进去；那些轮仍有 24 份「首行是 JSON」的 final.md（报告 §2.1 可读化修复前），已在 detail 注明。若你要「全历史」口径，这一项应为 FAIL——本工具不隐藏这个事实。
3. **W2.2 的「每任务有 final」**：任务书原话如此，但 task-0001 是**被驳回**任务，正确治理就是**没有** final。本工具按更严的治理语义判：approve 的任务必须有 final 且 sha256 与库一致；rejected 的任务**不得**有 final。这比字面要求更严，不是放宽。
4. **W3.2 的字符串**：脚本输出用检查项名 `[PASS] danger_full_access_false`，没有字面 `danger_full_access=false`；本工具从 `_wp9_a3/evidence/verify.json` 取 `a3.meta.danger_full_access=False` 作为等价证据（detail 已注明）。
5. **W1.4 判 FAIL 的原因**：报告 §1/§11 写 25/27，但 §12 P1-03 门禁行写「回归 27/27」。工具按任务书「报告写 27/27 则 FAIL」判 FAIL，并把该行原样打出。若 §12 的「回归」确指另一套 27 条集合，应由报告作者注明；在注明之前，同一份报告里 25/27 与 27/27 并存，不能算如实。
6. **W1.1 的 pytest 计数**：报告不同批次写过 773 / 776 / 914；本工具只认 §12 终检 914（阈值 ≥900），不认中间批次。
7. **pytest 的 stderr**：测试结束时可能打印一个 HTTP server 线程异常（本地 dev server teardown），不影响 `914 passed / 0 failed`；以 pytest 汇总行与退出码为准。

---

## 9. 本工具不能证明的事

- **真实用户可用性**：mock/夹具产物不等于公务员愿意用、看得懂。
- **合规书面意见**：本工具只核对签字栏是否空白，不能替代保密办/网信办/数据局函复，也不能判断等保/密评结论。
- **生产安全**：A3 只证明 read-only + ask + `danger_full_access=false` 的参考实现，不证明生产 RBAC、向量库分区、密钥管理已落地。
- **模型真实能力**：judge 45%、S1 6.3% 是**负面**结论；本工具不会把它们洗成正面。
- **跨环境等价**：内网 48G 预演、Milvus、systemd 真机仍阻塞（报告 §3.2），本机无法替代。

---

## 10. 本次自检结果（工具跑自己）

运行时间：**2026-12-01 11:17（+08:00）**；主机 `LAPTOP-4PQL7VO6`；Python 3.11.8。

```powershell
python 验收\verify_all.py      # 默认 A 层
```

**结果：PASS 29 / FAIL 2 / SKIP 0（共 31 项 = 30 项检查 + 工具自检 X.0），用时 2.7 分钟。**
只读自检 X.0：**PASS**（10 个关键交付文件运行前后 0 变化、0 丢失）。
原始结果：[`results/summary.md`](results/summary.md) / [`results/summary.json`](results/summary.json)。

### FAIL 清单（2 项）

| ID | 检查项 | 实测 | 为什么判 FAIL |
|---|---|---|---|
| **W1.4** | 回归定性（报告口径一致性） | `RESULT.md` 写「6/6 全部复现」；报告 §1.2 表写「回归集 \| 27/27 \| **25/27** \| **FAIL**」；但报告 §12 的 P1-03 门禁行写「门禁 pytest 914/0 + redteam 54/54 + **回归 27/27** + parity」 | 同一份报告对「回归」给出 25/27 与 27/27 两个值。按任务书「报告写 27/27 则 FAIL」判 FAIL；若 §12 的「回归」指另一套 27 条集合，应由报告作者注明，不能无区分地写 |
| **W2.3** | DSH 闭环双目录的审计文件 | e199-dsh：5/5 断言、`engine=dsh`、`mock=false`，但**没有** `exec-audit.ndjson` / `approval-audit.ndjson`（只有 `audit.ndjson`/`review_audit.ndjson`）；a2-dsh：两份都有且非空 | 任务书要求**两个目录都有**两份文件。e199 早于报告 §11.1 的「A2 L1/L2 审计恢复」，是真实差异，不是脚本误判 |

复现这两个 FAIL：

```powershell
python 验收\verify_all.py --only "W1.4,W2.3" --verbose
Select-String -Path 上线前五项关键工作-执行报告.md -Pattern "25/27","回归 27/27"
Get-ChildItem harness-v1\runs\e2e\e199-dsh\e199-dsh-01 | Select-Object Name,Length
Get-ChildItem harness-v1\runs\e2e\a2-dsh\a2-dsh-01  | Select-Object Name,Length
```

### 非 FAIL、但需要你知道的口径提示

1. **W2.4**：交付证据（e199/a2/demo-run/本次 mock，26 份 final）**全部可签阅**；但 E199 之前的 4 个历史 dsh 轮仍有 **24 份**「首行是 JSON」的 final.md。工具按交付范围判 PASS，若按「全历史」口径应判 FAIL——detail 已如实列出，不隐藏。
2. **W3.2**：`verify_a3_ro.py` 输出用检查项名 `[PASS] danger_full_access_false`，没有字面 `danger_full_access=false`；工具从 `_wp9_a3/evidence/verify.json` 取 `a3.meta.danger_full_access=False` 作为等价证据。
3. **W2.2**：task-0001 是**驳回**任务，正确治理就是**没有** final；工具按「approve 必有 final + rejected 必无 final」更严口径判，不是放宽。
4. **X.4**：G5 签字表第 419 行「日期」列填了 `2026-11-30`（执行日期）、姓名/签字为空。工具不判代签，但在 detail 里作为「日期有值、无签名」的口径提示列出；该报告正文写「签字栏留空」，两者有轻微出入，建议人工确认。
5. **W1.1**：报告不同批次写过 773 / 776 / 914；本工具只认 §12 终检 914（阈值 ≥900），不认中间批次。

### 怎么让结论更硬

- 想只复核 FAIL：`python 验收\verify_all.py --only "W1.4,W2.3" --verbose`
- 想复核全部数字：`python 验收\verify_all.py --verbose`，再按 `MANUAL.md` §6 的 5 个数字手工对账
- 想要 B/C 层的占位：`python 验收\verify_all.py --tier all`（B.1/B.2/C.1 会记 SKIP，不伪造 PASS）

