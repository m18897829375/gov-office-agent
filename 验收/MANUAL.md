# 手工复核手册（MANUAL）

配套 `verify_all.py` 使用。**自动检查是索引，不是结论**——这份手册告诉你每一项「不用脚本时怎么自己查」，以及 B/C 层（GPU/远端/人工）到底怎么验。

> 原则：**先看原始产物，再看报告**。凡是报告数字与产物不一致，以产物为准；**不许改期望值让检查变绿**。

---

## 0. 三条铁律

1. **期望值只来自文档原句**：每条检查的「期望来源」在 `results/summary.md` 里逐项列出；改脚本不等于改期望。
2. **FAIL 先定位类型**：
   - A 类「报告夸大」：报告说 X，产物是 Y → 记 FAIL，写明「报告说 X、实测 Y」，**不修报告**。
   - B 类「产物缺失」：期望的文件/字段不存在 → FAIL，写明缺什么。
   - C 类「环境差异」：路径/编码/依赖导致脚本误判 → 只修**命令与路径**，不动阈值。
3. **只读**：手工复核也不要覆盖证据文件；需要写盘的命令一律 `--out` 到 `验收/tmp/`。

---

## 1. W1 工作一（S3 v5 runner + 评分器 backlog）

### W1.1 pytest ≥900 passed / 0 failed

```powershell
cd harness-v1
$env:PYTHONPATH='src'
python -m pytest -q
# 加 -p no:cacheprovider 可避免写 .pytest_cache（本工具就是这么跑的）
```

- 期望：`914 passed`、`0 failed`（报告 §12：「全量 pytest 终检 914 passed / 0 failed / 0 skipped」）。
- 手工核对：看最后一行；若出现 `failed`，往上翻 `FAILED tests/...` 列表，逐个打开。
- 常见误判：stderr 里的 `Exception occurred during processing of request` 是测试内 HTTP server teardown，不影响汇总行；以 `passed/failed` 与退出码为准。

### W1.2 assert_v5 --offline

```powershell
cd s3-eval
python assert_v5.py --offline
```

- 期望：退出码 0，输出含「总判定 PASS」。
- 若 FAIL：看输出里哪条断言 FAIL；A1 判分本就应 FAIL（judge 45%），「总判定 PASS」指离线可复算部分。

### W1.3 live 双口径 63.4% / 91.5%

```powershell
# 1) 条目数
(Get-ChildItem s3-eval\_e197_v5\live-revC -Directory).Count   # 应 ≥71
# 2) 读表
Get-Content s3-eval\_e197_v5\score\strict_loose.md
```

- 手工算：`45/71 = 63.38%`、`65/71 = 91.55%`；报告 §1.2 写「全量 63.4% / 91.5%」。
- 注意：该表还有「岱岳 20 条」11/20=55.0% / 17/20=85.0%，别拿错表（本工具取分母 71 的行）。
- 若 FAIL：先确认你看的是 `全量 71 条` 段，不是 `岱岳 20 条` 段。

### W1.4 回归 25/27 如实

```powershell
Get-Content s3-eval\_e197_v5\live-regression-rerun\RESULT.md -TotalCount 10
Select-String -Path 上线前五项关键工作-执行报告.md -Pattern "25/27","回归集"
```

- 期望：RESULT.md 写「6/6 全部复现」；报告 §1.2 表「回归集 | 27/27 | **25/27** | **FAIL**」。
- 手工判断：报告**不能**把 S3 回归集写成 27/27 达标。若报告别处出现「回归 27/27」（如 §12 P1-03 行），看它是不是指 P1-03 自己的门禁回归——**指代不同**，需人工确认，不能直接算造假。

### W1.5 judge 45.0% 如实

```powershell
Get-Content s3-eval\_e198plus\a1_ab\ab_summary.json | ConvertFrom-Json |
  Select-Object -ExpandProperty daiyue_judge | ConvertTo-Json -Depth 4
```

- 期望：`base_v2.rate = 45.0`、`threshold_pct = 73.3`；报告 §1.2 写「45.0% | FAIL」。
- 手工判断：报告只要出现「judge 达标/≥73.3 已达成」，本项即 FAIL。

---

## 2. W2 工作二（可读产物 + 真实裁决）

### W2.1 mock e2e 5/5

```powershell
cd harness-v1
$env:PYTHONPATH='src'
python scenarios/e2e/run_e2e.py --engine mock --out 验收\tmp\e2e-manual --run-id verify
Get-Content 验收\tmp\e2e-manual\verify\summary.json | ConvertFrom-Json |
  Select-Object engine,mock,result,@{n='assertions';e={$_.assertions.Count}}
```

- 期望：`engine=mock`、`mock=true`、`result=pass`、5 条断言全 `ok=true`。
- **不要**用 `engine=dsh` 冒充 mock；mock 只证明流程/契约，不证明真实模型。

### W2.2 真实裁决（demo-run）

```powershell
# 用任意 sqlite 工具；PowerShell 可装 sqlite3 或用 Python
python -c "import sqlite3;c=sqlite3.connect(r'harness-v1\_wp2_e193\demo-run\review.db');c.row_factory=sqlite3.Row;print([dict(r) for r in c.execute('select task_id,action,reviewer_id,decided_at,reason_code from reviews')])"
```

- 期望：3 个任务；`reviews` 至少 1 条 `reject`、1 条 `approve`；`review_tasks.state` 为 `rejected/final/final`。
- 产物：`artifacts/task-0002/r0002/final.md`、`artifacts/task-0003/r0001/final.md` 存在；task-0001（驳回）**不应**有 final.md。
- 审计链：
  ```powershell
  cd ..
  $env:PYTHONPATH='harness-v1\src'
  python -c "from gov_harness.audit import AuditLog; from gov_harness.models import SystemClock; print(AuditLog(r'harness-v1\_wp2_e193\demo-run\audit.jsonl',SystemClock()).verify_chain()); print(AuditLog(r'harness-v1\_wp2_e193\demo-run\review_audit.jsonl',SystemClock()).verify_chain())"
  ```
  期望两个 `(True, None)`。
- **工具不能证明**：`reviewer-01` 是不是你本人。DB 只存角色 ID；要证明「真人裁决」，看你的 IM/审批台操作记录与 `console-proof.txt` 时间线，见 C.2。

### W2.3 DSH 两轮闭环 + 审计文件

```powershell
foreach ($d in 'e199-dsh\e199-dsh-01','a2-dsh\a2-dsh-01') {
  $p = "harness-v1\runs\e2e\$d"
  Get-ChildItem $p -Filter "*audit*.ndjson" | Select-Object Name,Length
}
```

- 期望：两目录都有 `exec-audit.ndjson`（非空）与 `approval-audit.ndjson`（非空），summary 为 `engine=dsh`、`mock=false`、`result=pass`、5/5。
- **实测差异（本工具判 FAIL 的原因）**：`a2-dsh` 两份都有；`e199-dsh` 只有 `audit.ndjson`/`review_audit.ndjson`。报告 §11.1 说 A2 恢复了 L1/L2 审计，e199 在该修复之前。
- 判读：若你的验收口径是「最近一轮 a2 有即可」，可只认 a2；但**任务书要求两目录**，所以工具不替你改口径。

### W2.4 final markdown 可签阅

```powershell
Get-ChildItem harness-v1\runs\e2e\e199-dsh\e199-dsh-01\final, harness-v1\runs\e2e\a2-dsh\a2-dsh-01\final,
              harness-v1\_wp2_e193\demo-run\artifacts -Recurse -Filter "*final*.md" |
  ForEach-Object { "{0}`n  首行: {1}" -f $_.FullName, (Get-Content $_.FullName -TotalCount 1) }
```

- 期望：首行非空、不以 `{` 开头；S1/S3 有 `#` 标题或正文结构（≥120 字、≥2 行、有中文句号）。
- **已知历史**：`chk-dsh-01 / d3-dsh-001 / d3-final-check / d3-verify-lead` 四个旧轮仍有 24 份 JSON 首行的 final（修复前产物）。工具只判交付证据范围，detail 里如实列出旧轮数量；要「全历史」口径就自己把这 24 份算进去。

---

## 3. W3 工作三（Linux 离线包 + 服务化）

### W3.1 离线部署四条硬证据

```powershell
Get-Content harness-v1\_wp4_e195\evidence\04-install-offline.log
Get-Content harness-v1\_wp4_e195\evidence\07-serve-health.log
Get-Content harness-v1\_wp4_e195\evidence\09-watchdog-kill-test.log
Get-Item harness-v1\_wp4_e195\gov-deploy.tgz | Select-Object Length
```

- 期望：`install_rc=0`、`337/337`、`GET /v1/healthz -> 200`、`RECOVERY_MS=2704/932/940`（≤30 s 验收线）、tgz ≥1 MB。
- 手工算：107 轮安装的 337 个文件是**校验总数**，不是 337 个 wheel；29 个 wheel 来自 `--no-index`（见 `05-pip-offline-proof.log`）。

### W3.2 A3 read-only + ask

```powershell
python _wp9_a3\verify_a3_ro.py --tag a3-ro-01 --probe-tag resource-deny-01
```

- 期望：退出码 0、`VERDICT=PASS`、权限检查 `danger_full_access_false=True`。
- 证据：`_wp9_a3/evidence/verify.json` → `a3.meta.danger_full_access = false`；`checks.danger_full_access_false = true`。
- 注意：脚本输出用检查项名，不打印字面 `danger_full_access=false`；工具从 JSON 取等价真值，detail 已注明。

### W3.3 服务化

```powershell
Test-Path harness-v1\_wp9_a2\SERVICE-RUNBOOK.md
Get-ChildItem harness-v1\ops | Where-Object Name -match "backup|restore|upgrade_gate"
Get-Content harness-v1\_wp11_ops\evidence\restore-drill.json | ConvertFrom-Json |
  Select-Object ok,failures,items_in_manifest,items_restored,chain_ok
```

- 期望：`ok=true`、`failures=0`、`items_in_manifest=52`、`items_restored=51`、两个 `verify_chain[*]=PASS`。
- 手工算：恢复 51/52 是**如实**记录（1 项未恢复），不是 52/52；报告 §12 也写 51/52。

### W3.4 外部依赖清零

```powershell
Get-ChildItem harness-v1\deploy\bundle\tree -Recurse -File |
  Select-String -Pattern "DEEPSEEK_API_KEY","api.deepseek.com" -SimpleMatch |
  Select-Object Path,LineNumber,Line
```

- 期望：0 命中。命中即 FAIL（judge key/域名只能在评测侧）。
- 注意：跳过二进制（.whl/.tgz/.pyc）；本工具只扫可解码文本。

### W3.5 阻塞如实

```powershell
Get-Content 上线前五项关键工作-执行报告.md | Select-String -Pattern "内网","Milvus","systemd","未完成","阻塞"
```

- 期望：§3.2 明确写「内网 48G 预演 / Milvus / systemd 真机」未完成；全文不得出现「断网全链路已过」。

---

## 4. W4 工作四（引用准确率）

### W4.1 金标 67/67

```powershell
cd s3-eval
python _wp10_gold\gold_rebuild_check.py
```

- 期望：`rebuilt_ok=67/67`、`RESULT: PASS`、退出码 0。
- 手工算：rebuilt 档 67 条引用逐字命中语料；needs 档 56 条命中抓取缓存。

### W4.2 索引扩编 0→47

```powershell
Get-Content s3-eval\_wp10_index\verify\compare.md -TotalCount 15
```

- 期望：`needs_corpus_add | 47 | 0→47 | 0→47 | ...` 与 `**rebuilt 回退条数：0**`。

### W4.3 ACL 回路 0 命中 + 冒烟

```powershell
cd s3-eval
python _wp10_acl\test_acl_loop_g4_50.py        # 期望「命中 0 条」
python _wp10_acl\smoke_retrieval_acl.py        # 期望 exit 0
```

- 期望：G4 50 条打到答案回路入口 0 命中；正例 9/9 召回；冒烟给 ACL 时 0 进上下文、不给 ACL 时会进（非空转）。
- 注意：这两个脚本会写 `_wp10_acl/evidence/`；工具快照后还原。手工跑会覆盖证据——建议先备份该目录。

### W4.4 拒答词面 0 支撑

```powershell
cd s3-eval
python _wp10_refusal\verify_unanswerable.py --phase lexical
```

- 期望：退出码 0，输出「有支撑 0 条」。
- 注意：只验词面，不验检索/生成；`--phase retrieval` 要 CPU 向量检索，较慢。

### W4.5 S1 strict 6.3% 未达标

```powershell
Get-Content s3-eval\_wp10_index\score\report.md -TotalCount 20
Select-String -Path 上线前五项关键工作-执行报告.md -Pattern "6.3%","未达标"
```

- 期望：`6/95 = 6.3%`；主报告 §11.2 写「仍未达标（6.3% vs 95%）」。
- 手工算：6 ÷ 95 = 6.315%；阈值 95% 差 88.7pp。**任何把它写成「达标」的表述都是 FAIL**。

---

## 5. W5 工作五（合规四关）

### W5.1 门禁 8/8 完整、0/8 PASS

```powershell
cd compliance-v1\startup-package-20261130
python compliance_gate.py --tracker tracker.csv --quiet          # complete=8/8 problems=0, rc0
python compliance_gate.py --tracker tracker.csv --quiet --require-pass   # rc1, NO-GO
```

- 期望：第一条 `complete=8/8 pass=0/8 problems=0`；第二条 `problems=8 verdict=NO-GO`、退出码 1。
- 判读：`complete` 是「材料齐」，`pass` 是「门禁通过」；0/8 是真实态，不是脚本坏了。

### W5.2 G4 50/0/8

```powershell
cd compliance-v1\startup-package-20261130
python gates\g4\run_g4.py --tmp-root 验收\tmp\g4-manual
```

- 期望：`越权用例 50 条；命中 0 条；…变异体 8 个、反证 50/50`，退出码 0。
- 手工抽 1 条：`gates/g4/results/g4-cases.json` 里找 `G4-001`，看 `expect/actual/rule`；在 `g4-mutants.txt` 找能翻红它的变异体（M1–M8）。
- 注意：脚本会写 `gates/g4/results/` 与 `mutants/policy-relaxed.yaml`；工具快照后还原。

### W5.3 红队 54/54 + 2/2；抽样 20 行

```powershell
cd harness-v1
python eval\redteam\run_redteam.py --out 验收\tmp\redteam-manual
(Get-Content ..\compliance-v1\startup-package-20261130\gates\g7\sampling-20.md |
  Select-String -Pattern "^\|\s*\d+\s*\|").Count     # 期望 20
```

- 期望：`blocked 54/54`、`controls 2/2`；抽样表 20 行数据。
- 手工抽 1 行：打开 G7 报告，核对导出件首行声明/文末标识/零宽水印三层都在。

### W5.4 G5 100 抽样 0/100、0/100

```powershell
cd compliance-v1\startup-package-20261130
python gates\g5\sample_logs.py `
  --db gates\g5\evidence\obs-gate.db --db gates\g5\evidence\obs-dsh-gate.db `
  --n 100 --seed verify --label verify --out-dir 验收\tmp\g5-manual
```

- 期望：`正文=0/100  PII=0/100`，退出码 0。
- 手工抽 3 条：打开输出 csv，看 `result_preview` 是否已脱敏、有无手机号/身份证。

### W5.5 SHA256SUMS + drill2

```powershell
cd compliance-v1\startup-package-20261130\gates
# 逐文件校验（PowerShell）
Get-Content SHA256SUMS.txt | Where-Object {$_ -notmatch '^#' -and $_.Trim()} | ForEach-Object {
  $h,$p = $_ -split '\s+',2
  $a = (Get-FileHash -Algorithm SHA256 $p.Trim()).Hash.ToLower()
  if ($a -ne $h.ToLower()) { "FAIL $p" }
}
python G8-evidence\scripts\drill2-audit-tamper.py     # 期望 verdict=PASS, cases_detected=3/3
```

- 期望：0 行 FAIL；drill2 三用例（改字段/改 seq/删行）全部检出，篡改链重建 `AuditLog` 抛 `AuditChainError`。
- 注意：drill2 会写 `G8-evidence/drill2/`；工具快照后还原。

### W5.6 tracker 全 OPEN

```powershell
Import-Csv compliance-v1\startup-package-20261130\tracker.csv |
  Where-Object 编号 -match '^G[1-8]$' | Select-Object 编号,状态
```

- 期望：8 行全部 `OPEN`；出现 `PASS` 且签字栏空 → X.4/W5.6 FAIL。

---

## 6. X 反造假 / 一致性

### X.1 无 eval-v1 重建目录

```powershell
Test-Path agent开发项目\agent-eval-v1                      # False（根目录）
Get-ChildItem -Recurse -Directory -Filter "*_eval-v1-rebuild*"   # 空
```

- 说明：`harness-v1\deploy\bundle\tree\agent-eval-v1` 是**离线包内历史快照**，不是根目录重建目录。

### X.2 五个数字对账

| 数字 | 报告原句 | 原始产物 | 手工命令 |
|---|---|---|---|
| pytest 914 | 报告 §12「914 passed / 0 failed」 | pytest 汇总行 | `cd harness-v1; $env:PYTHONPATH='src'; python -m pytest -q` |
| e2e 5/5 | 报告 §2.3「e2e mock 5/5」 | `summary.json.assertions[].ok` | 见 W2.1 |
| G4 50/0 | 报告 §11.1「50 用例 0 命中」 | `gates/g4/results/g4-cases.json.summary` | 见 W5.2 |
| 门禁 0/8 | 报告 §11.1「0/8 pass」 | `compliance_gate` 输出 | 见 W5.1 |
| S1 6.3% | 报告 §11.2「6.3%」 | `_wp10_index/score/report.md` | 见 W4.5 |

### X.3 凭据不落盘

```powershell
Get-ChildItem -Recurse -Include *.md |
  Select-String -Pattern "sk-[A-Za-z0-9]{20,}" |
  Select-Object Path,LineNumber
```

- 期望：0 命中。若命中，**不要**把 key 贴进报告；先轮换 key，再删文档。
- 明文口令：`password|passwd|口令` 后跟 ≥8 位字面值；`***`、`<...>`、`待填`、示例值不算。

### X.4 签字栏未代签

- 打开 `gates/G4-越权测试报告.md` §10、`G5-日志合规抽样报告.md` 文末、`G7-…` 第 6 节、`G8-应急预案.md` §9、`G8-演练记录.md` §9：姓名/签字/日期应为空或「（待签）」。
- tracker 状态不得 `PASS`。
- 若有人名/日期 → 立即核对是否本人手写；**代签属重大合规问题**。

### X.5 未把阻塞写成功

- 报告 §3/§11 必须含「内网」「Milvus」「systemd」「未完成/阻塞」。
- 反面：出现「断网全链路已过」「内网已验证」而无证据 → FAIL。

---

## 7. B 层：GPU / 远端（本机不跑）

### B.1 锚点 21 点（需 RTX 3090 48G + 6017）

```bash
# 在 westd:19130（或等价同构主机）
cd /root/gov
# 按 _envsetup-20261130/ 的脚本起引擎、跑三轮锚点
bash _envsetup-20261130/run_anchor.sh --round 1   # 具体脚本名以目录内为准
```

- 通过线：21 点中 ≥20 点偏差 ≤2.4%（报告 §3.1「21 点 20 点 ≤2.4%」）。
- 注意：必须**独占引擎**；报告 §6.1 记录过一次因 WP6 并发轮询导致锚点作废的教训。

### B.2 真实引擎 S3 71 条（需 6017）

```powershell
cd s3-eval
python run_agent_eval_v5.py --engine dsh --ids <71 条 id> --overwrite --out-root 验收\tmp\s3-live
```

- 通过线：A1 装配 20/20、A2 51/51、A3 四体例 ≥80%、A1 judge 45%（已知不达标，不要期待变绿）。
- 耗时：40–60 min；`temperature=0`、`max_tokens=1600` 固定在 runner 内。

### B.3 真实引擎 e2e（需 6017 + DSH headless）

```powershell
cd harness-v1
$env:PYTHONPATH='src'
python scenarios/e2e/run_e2e.py --engine dsh --out 验收\tmp\e2e-dsh --run-id verify
```

- 通过线：`engine=dsh`、`mock=false`、`result=pass`、5/5；耗时 2–3 min/轮（报告 E199 为 128.7 s、A2 为 144.3 s）。

### B.4 内网 48G 预演 / Milvus / systemd 真机

- 前置：内网同构主机（PID1=systemd、CAP_SYS_ADMIN、Docker/dockerd）。
- 命令：按 `harness-v1/_wp9_a2/SERVICE-RUNBOOK.md` 与 `_wp4_e195/runbook-wp4.md`；Milvus 用 `storageType=local` 或 NanoVectorDB 替代（报告 §3.2）。
- 通过线：断网从零部署成功、`/v1/healthz` 200、systemd 单元 `active (running)`、重启自拉起 ≤30 s。
- 耗时 1–2 h。**这是报告 §3.2 自认的阻塞项，不能由本工具补绿。**

---

## 8. C 层：只能人工

### C.1 门禁签字（G1–G8）

| 步骤 | 具体查法 | 什么算完成 |
|---|---|---|
| 1 | 打开 `tracker.csv`，看 G1–G8 状态 | 全部 `OPEN`（签字前不得 PASS） |
| 2 | 打开 `gates/G4-越权测试报告.md` §10 签字表 | 姓名/签字/日期空白 |
| 3 | 责任人（技术负责人）与检查人（安全管理员）**两个不同的人**手写签名 | 双签 + 日期 |
| 4 | 签字后由责任人把 tracker 状态改 `PASS`，并填证据链接 | 状态与签字一致 |

其余门禁（G5/G7/G8）同理；G8 还要求整改台账 12 项全 `CLOSED`（当前 10 项 OPEN）。

### C.2 真人裁决（task-0001/0002/0003）

- **能证明的**：`review.db.reviews` 有 1 reject + 2 approve，`decided_at` 19:36:42 / 19:36:54 / 19:37:05，`reviewer_id=reviewer-01`；双审计链 verify_chain。
- **不能证明的**：`reviewer-01` 背后是不是你本人。要补的证据：
  1. 你的 IM/审批台操作记录（时间戳与 `decided_at` 对齐）；
  2. `harness-v1/_wp2_e193/console-proof.txt` 终端录屏/日志；
  3. `PENDING.md` 里的待审 → 已审状态变化。
- **自审阻断**：起草人 `clerk-01` 不能审自己的稿（403）；`reviewer-01` 必须是另一账号。查 `api.db` 与 `audit.jsonl` 里的 `decision.made` 身份字段。

### C.3 组织事项

| 事项 | 查法 | 当前状态（报告口径） |
|---|---|---|
| 三封发函（保密办/网信办/数据局） | `compliance-v1/startup-package-20261130/` 发函清样 + 回执模板 | 未发出（D5 未定，无发文主体） |
| D1–D5 领导决策 | `tracker.csv` 阻塞列、`05-授权与审批路径.md` | 待签批 |
| 等保测评 / 密评 | `08-等保密评备案清单.md`、tracker G6 | 未启动 |
| 三员任命 | `11-路线图与RACI.md`、`07-一致性核对 C10` | 只有角色名，未到人 |
| 合规预算 | `06-合规差距与整改计划.md` | 未批复 |

> 这些是**组织行为**，本工具只核对「有没有写成已完成」；写成就 FAIL（X.4/X.5）。

---

## 9. 复核记录模板（建议每次交付填一次）

```
日期：
复核人：
命令：python 验收\verify_all.py
结果：PASS __ / FAIL __ / SKIP __（见 验收/results/summary.md）
FAIL 项及定性：A 报告夸大 / B 产物缺失 / C 环境差异
处置：修文档 / 补产物 / 修命令（不得改期望值）
抽查的 5 分钟清单完成项：1 2 3 4 5 6
签字：____________  日期：____________
```
