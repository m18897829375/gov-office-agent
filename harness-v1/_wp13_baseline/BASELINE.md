# WP13 接入前基线（SA-1 取证）

> 取证时间：2026-12-01 18:34 – 18:42（Asia/Shanghai）
> 执行人：SA-1 子代理（模型 DeepSeek-Flash）
> 工作目录：`C:\Users\ASUS\Desktop\agent开发项目\harness-v1`
> 原则：**只读产品代码/配置/评测资产**；只新建 `_wp13_baseline/` 与 `runs/e2e/baseline-20261201/`；未重启、未停止任何引擎/隧道/进程。

---

## 0. 一句话结论

基线**健康且可复算**：6017 引擎 health=200、pytest **925 passed / 0 failed / 0 skipped**、DSH 三场景 e2e **result=pass（5/5 断言）**、部署包**不含 DSH 本体**（原文见 §5）、profile 四个技能类插件均 `disabled: true` 且 `setup_home --check` 为 `ok=True`。**无阻塞项**。

---

## 1. 环境健康

| 检查项 | 命令 | 结果 |
|---|---|---|
| 6017 引擎 | `curl.exe -s -o NUL -w "%{http_code}" http://127.0.0.1:6017/health` | **200**（健康，body 为空） |
| 19130 | 同上 | **000**（本机无监听；19130 是**远端实例的 SSH 端口**，不是本机端口） |
| 18303 | 同上 `/health` | **404**（进程在跑：python/uvicorn，即 WP12 GUI） |
| DSH 版本 | `runtime\cli\bin\dsh.cmd --version` | **0.2.2-rc.5** |

### 1.1 实例/端口口径（与日志 0.1 的「19130/6017」对齐）

```
"C:\Windows\System32\OpenSSH\ssh.exe" -i C:\Users\ASUS\.ssh\autodl_3090 -p 19130
  -o IdentitiesOnly=yes -o StrictHostKeyChecking=no -o ServerAliveInterval=30
  -o ExitOnForwardFailure=yes -N -L 6017:127.0.0.1:6017 root@connect.westd.seetacloud.com
```

- **19130** = AutoDL 实例 `westd` 的 SSH 端口（本机不监听，`Get-NetTCPConnection` 无此端口）；
- **6017** = 本机 `-L 6017:127.0.0.1:6017` 隧道到实例上 vLLM 的 6017；本机 6017 的监听进程是 **`ssh` (PID 5068)**，不是 vLLM 本体；
- 因此「本机 6017 health=200」等价于「隧道通 + 远端 vLLM 在跑」。模型 `moe-a3b` 经 `http://127.0.0.1:6017/v1` 访问（`dsh/profile/cordis.patch.yml:26–37`）。

### 1.2 其它端口/进程观测（只读，未干预）

| 端口 | PID | 进程 | 说明 |
|---|---|---|---|
| 6017 | 5068 | `ssh` | vLLM 隧道 |
| 18303 | 4584 | `python` | WP12 GUI（uvicorn，`/health` 404 属其路由未定义，根路径 200） |
| 51465 | 2548 | `DeepSeek Harness` | 本会话 DSH Web GUI |

- 18303 上的 WP12 GUI **当时空闲**：`验收\tmp\gui-dsh-run\journal.ndjson` 最后一条 `created_at=2026-12-01T18:09:48.496087`，距本次 e2e 启动（18:37）已 **28 分钟**无写入。故未触发并发争用，也未杀掉它。
- 证据：`_wp13_baseline/env.txt`

---

## 2. pytest 基线

```powershell
$env:PYTHONPATH='src'
python -m pytest tests -q
```

| 指标 | 值 |
|---|---|
| passed | **925** |
| failed | **0** |
| skipped | **0** |
| 用例耗时 | **101.03 s**（`925 passed in 101.03s (0:01:41)`） |
| 进程墙钟 | **106.5 s** |
| 退出码 | **0** |
| 失败项 | 无 |

- 证据：`_wp13_baseline/pytest.log`（控制台全文）、`_wp13_baseline/pytest_elapsed.txt`（墙钟）
- 环境：Python **3.11.8**（`python --version`）

**与既有文档的口径漂移（如实记录，非本轮结论）**：

- `deploy/README.md:101–102` 记 `394 passed + 3 skipped`（离线演练，包内排除 node 用例）；
- `docs/office-business-contract.md:167` 记 `pytest 914 passed`（E205/E206，2026-11-30）；
- 本轮 **925 passed / 0 skipped**。三者差异来自**用例集增长与运行环境不同**（包内 vs 开发仓），**不可横比**，本轮数字仅作 WP13 起点。

---

## 3. DSH 三场景 e2e 基线

前置：6017 health=200 ✅；`dsh\dsh-home\profiles\biz\cordis.patch.yml` 存在 ✅（且与模板 SHA256 一致，见 §6）。

```powershell
$env:PYTHONPATH='src'
python scenarios\e2e\run_e2e.py --engine dsh --scenario all `
  --out runs\e2e\baseline-20261201 --run-id baseline-01 `
  --base-url http://127.0.0.1:6017 --model moe-a3b `
  --dsh-home "C:\Users\ASUS\Desktop\agent开发项目\harness-v1\dsh\dsh-home" `
  --dsh-profile biz --dsh-timeout 300
```

### 3.1 结果（`runs/e2e/baseline-20261201/baseline-01/summary.json`）

| 字段 | 值 |
|---|---|
| `engine` | **dsh** |
| `mock` | **false** |
| `result` | **pass** |
| `duration_s` | **136.19**（进程墙钟 138.1 s） |
| `run_id` | baseline-01 |
| 退出码 | **0** |

**断言 5/5 全过**：

| # | 断言 | 结果 |
|---|---|---|
| 1 | three_scenarios_full_review_cycle | PASS |
| 2 | final_only_after_approved_and_finalize_denied | PASS |
| 3 | one_write_one_tool_call_one_trajectory | PASS |
| 4 | dual_chains_ok_and_trace_linked | PASS |
| 5 | dsh_events_not_lost_vs_tool_calls | PASS |

### 3.2 会话与事件计数

| 指标 | 值 |
|---|---|
| DSH 会话数 | **7**（S2-initial-01、S2-revise-02、S3-initial-03、S3-revise-04、S1-initial-05、S1-revise-06、S2-initial-07） |
| `dsh.events_total` | **169** |
| `dsh.tool_calls_total` | **30** |
| 全部会话 `exit_code` / `timed_out` | 0 / false（无超时、无崩溃） |
| 单会话耗时区间 | 15.09–21.95 s |

`summary.json` 的 `counts`：`audit=71`、`events=75`、`final_files=4`、`reviews=8`、`tasks=4`、`trajectory=49`。

> **口径提醒**：`dsh.events_total=169` 是 7 个会话事件行的算术和；顶层 `events.ndjson` 的 `counts.events=75` 是**合并后去重的事件数**，两者不是同一指标，不可互相校验为「丢事件」。断言 5 已单独校验 `dsh_events_not_lost_vs_tool_calls` 且 PASS。

### 3.3 失败断言 / 重跑

- **失败断言：0 条**；`result=pass`。
- 因首跑即全过，**未执行 baseline-02**（任务书仅在失败时要求复现性二次跑）。`runs/e2e/baseline-20261201/` 下**只有 `baseline-01` 一个目录**，无隐藏的失败批次。

- 证据：`runs/e2e/baseline-20261201/baseline-01/`（`summary.json`、`events.ndjson`、`trajectory.ndjson`、`audit.ndjson`、`exec-audit.ndjson`、`approval-audit.ndjson`、`dsh/<label>/events.jsonl`、`final/`）、`_wp13_baseline/e2e-baseline-01.log`

---

## 4. s3-eval 现有基线

> **全部为「现有基线，非本轮重跑」** —— 本轮**未重跑任何一条 s3-eval 用例**，只读取既存 summary/report。所有小数均为原文件原文转抄，可在所列路径复算。
> 数据集根目录：`C:\Users\ASUS\Desktop\agent开发项目\s3-eval`（harness-v1 的同级目录，**只读**）。

| 套件 | 条数 | 关键数字 | 文件路径 | 备注 |
|---|---|---|---|---|
| **S1**（政策问答/RAG 引用） | **100 条 / 123 条引用**（rebuilt 67、needs 56） | 严格 r_citation **6.3%**（6/95）；宽松 **11.6%**（11/95，均值 0.1316）；对比 E198 基线 15.8% / 20.0% | `s3-eval/_wp10_index/score/report.md` §1（第 10–12 行）；对照 `s3-eval/_wp7_e198/eval-100/report.md`（15.8%） | 出口阈值 95%，差 88.7pp。日志编号 **E204** §5（见 `docs/office-business-contract.md:161–163`，原文路径 `C:/Users/ASUS/Desktop/workspace/tasks/experiment-log.md`，本机不可读，**编号来源仅能追溯到转引**） |
| **S2**（公文初稿） | **50 条**（v1.2） | r_elem **0.960**、r_struct **0.970**、r_cite 精确率 **0.8966**（n=29）、ghost **3 条 / 6.0%**、r_num **0.9531**、r_num_strict **0.9359**、pcode 编造率 **0.02**、硬检三项全过 **42/50**、len_band **0.86** | `s3-eval/TOPUP-INCREMENTAL-EVAL-REPORT.md` §2.3（第 71–84 行）；数据 `s3-eval/agent-score-s2-v1.2-summary.json` | 行数实测 50 |
| **S3**（会议纪要） | **71 条** | 双口径：严格 **63.4%**（45/71）、宽松 **91.5%**（65/71），**含 degraded**；剔除 degraded 后严格 45/51 = 88.2%。另 r1 决策 1.0、r8 数字可溯 1.0、r3 v2 0.495、generic 2/3、semantic_misbind 10、tense_flip 29 | `s3-eval/_e197_v5/score/strict_loose.md`（live rev-C）；存量评分器口径 `s3-eval/SCORER-V5-REPORT.md`（D 组 71 条严格 49.3% → 66.2%） | **两套数字不可横比**：63.4% 是 live-revC 新跑；66.2% 是存量 corpus 用 v5 重算 |
| **回归集** | **27 条** | ① 评分器回归（打 `runs/agent-s3-v4`）**27/27 PASS**，同 27 条打向修复前 A 组仅 5/27（非空转）；② live rev-C **25/27**（FAIL 2 条：`s3-dc-0030`、`s3-dc-0032`） | ① `s3-eval/_v5_e192/regression.txt`、`SCORER-V5-REPORT.md:14–15`；② `s3-eval/_e197_v5/assert/regression_v5.md` | 两条 FAIL 经 lead 复跑 6/6 + 救援版 6/6 判为**模型侧格式缺陷**（裸 `<tool_call>` + 截断 JSON），非评分器抖动；见 `上线前五项关键工作-执行报告.md:45` |
| **S4**（公文审校） | **21 条**（全部 L0） | r_recall 均值 **0.81**（detected 17/21）、r_recall_wrong **0.905**、r_correction **0.714**、条件纠正 **0.882**（n=17）、误报 2 条 / r_precision **0.905**、false_notfound 0.0；分模式：guided 17 条 0.88、**blind 4 条 0.5** | `s3-eval/runs/s4-v1/agent-score-s4-summary.json`（`all` 与 `by_eval_mode` 段） | 数据集 `s3-eval/s4-eval-set-v1.jsonl` 行数实测 21。⚠ **与转引不一致**：`docs/office-business-contract.md:166` 转引「高风险召回 0.526 / 整体 0.597」，来源 `reports/summary_onepager.md` 本机已不存在，文档自标**待复核**；本地 summary 给的是 0.81 / blind 0.5。两者口径不同，本轮**不裁定**，并列披露 |
| **S5**（字段抽取） | **30 条** | 槽位准确率 **1.0**（150/150）、完全正确 **30/30**、JSON 解析 **30/30**、null 正确率 1.0（8/8）、null 编造 0 | `s3-eval/runs/s5-v1/agent-score-s5-summary.md` | 数据集 `s3-eval/s5-eval-set-v1.jsonl` 行数实测 30；分难度 easy 7 / medium 7 / hard 16 |

**覆盖判定**：S1 / S2 / S3 / 回归 / S4 / S5 **六项全部找到**，无「未找到，待复核」项。

**唯一待复核点**：S4 的 `0.526 / 0.597` 转引值（原始 `reports/summary_onepager.md` 已随 eval-v1 于 2026-11-30 删除，只剩转引）。该项与本机 `agent-score-s4-summary.json` 的 0.81 不一致，需重跑或补原始报告才能定口径。

---

## 5. 部署基线

### 5.1 「不含 DSH 本体」原文

`deploy/README.md:4`：

> 包内只含 Python 侧（控制面/工具/上下文/评测/训练记录）+ 全部 wheel + 评测夹具；**不含**模型权重、CUDA 驱动、**DSH 本体**、Pacer。

`deploy/README.md:91`（§5「本包**不含**（必须另行部署）」表首行）：

> | **DSH 本体** | 按官方包安装，**版本 pin `0.2.2-rc.5`**；本包不替它做升级 |

交叉印证：`docs/office-business-contract.md:169` 把「部署包是否含 DSH」判为**不含**，并注「必须改（见 ADR 0001）」。

### 5.2 物证（只读核对，未改包）

- `deploy/bundle/tree/harness-v1/` 顶层目录实测：`api`、`authz`、`context`、`deploy`、`doc`、`eval`、`obs`、`plugins`、`policy`、`sandbox`、`scripts`、`spike`、`src`、`supply`、`tests`、`training` —— **无 `dsh/` 目录**。
- `deploy/bundle/checksums.txt` 全文仅 1 处含 `dsh`，是文件名 `03-DSH原生能力核对.md`（文档，非运行时）；含 `deepseek` 的条目 **0** 处。
- 包内**也无 `mcp/`**（`mcp/business_server.py` 是 e2e 用的业务 MCP server，未随包发布）——这是 WP13「DSH 成为唯一运行时」需要一并处理的缺口，本轮只记录不改。

### 5.3 包与验证脚本概况（只读）

| 文件 | 大小 | 作用 |
|---|---|---|
| `deploy/install.sh` / `install.ps1` | 6851 / 8351 B | 安装、校验、回滚；按 manifest `platform` 断言，装错平台直接拒绝 |
| `deploy/verify_install.py` | 8311 B | 装后自检（README §4 列 5 项，§7.1 追加 `authz` 第 7 项） |
| `deploy/serve_api.py` | 4612 B | API 进程入口；**监听前**调 `supply.startup_guard.guard_or_raise`，未授权即 exit 2 |
| `deploy/bundle/build_bundle.py` | 22341 B | 构建包；`RUNTIME_DIRS` 断言、tree 一致性检查 |
| `deploy/bundle/` | — | `tree/`、`wheels/`、`wheels-linux-cp311/`、`wheels-linux-cp312/`、`manifest{,-linux-cp311,-linux-cp312}.json`、`checksums{,-linux-cp311,-linux-cp312}.txt`、`BUILD-PROVENANCE.json` |
| `deploy/bundle.tgz` | 29793652 B | 已构建的包体 |
| `deploy/systemd/gov-api.service`、`gov-opa.service` | — | API 单元 / 可选 OPA sidecar |

> 注：`deploy/README.md:77` 写「5 项」自检、`:118–129` 又写「第 7 项 authz」，文档内部数字不一致（**文档缺陷，非代码缺陷**）。本轮只记录。

---

## 6. DSH profile 现状

主文件：`dsh/profile/cordis.patch.yml`（160 行，模板/单一来源）。

### 6.1 四个技能类插件的 disabled 状态

| 插件 id | `disabled` | 行号 | `dsh/dsh-home/profiles/biz/cordis.patch.yml` |
|---|---|---|---|
| `tool-skill` | **true** | 69–70 | 同（文件逐字节一致） |
| `agent-instructions` | **true** | 120–121 | 同 |
| `skill` | **true** | 122–123 | 同 |
| `skill-filesystem` | **true** | 124–125 | 同 |

上下文（`dsh/profile/cordis.patch.yml:119`）：注释「系统提示里不再注入 AGENTS.md / 技能目录（避免把宿主工作区约定带进业务会话）」，随后是 `agent-instructions` / `skill` / `skill-filesystem` 三条 disabled。

其它关键面：`tool-skill` 之外的 30 余个原生工具（fs / bash / pwsh / jobs / web / subagent / workflow / goal / plan / todo / plugin-manager）**全部 disabled**（第 55–118 行）；唯一 MCP 是 `mcp-business`（第 127–148 行，6 个业务工具）；两层策略插件 `@gov/pre-execute` + `@gov/approval` 由 `insert` 注入（第 156–160 行）。模型路由 `moe-a3b → http://127.0.0.1:6017/v1`（第 21–42 行）。

### 6.2 模板与生效副本一致性

| 文件 | SHA256 |
|---|---|
| `dsh/profile/cordis.patch.yml`（模板） | `CF139F4F1EA1D4B7A9228D7683BBE44CDF46A65CAE849DC039FAB796613D3ED5` |
| `dsh/dsh-home/profiles/biz/cordis.patch.yml`（生效） | `CF139F4F1EA1D4B7A9228D7683BBE44CDF46A65CAE849DC039FAB796613D3ED5` |

**identical = true**（两份逐字节相同，无漂移）。

### 6.3 `dsh/setup_home.py --check`（只读检查，未修改）

```powershell
$env:PYTHONPATH='src'; python dsh/setup_home.py --check
```

- 退出码 **0**；末行 `home=...\dsh\dsh-home check=True ok=True`
- 8 项全部 `unchanged`：`cordis.yml`、`package.json`、`cordis.patch.yml`、`node_modules/@gov/pre-execute`、`@gov/approval`、`@gov/shared`、`policy.dsh.rules.json`、`sessions`
- 证据：`_wp13_baseline/env.txt` §setup_home

**e2e 跑完后复检（18:44）**：再次 `--check` 仍为 **8 项 `unchanged`、`ok=True`、退出码 0**，无漂移。

> 观察到一处引擎侧副作用（**非本代理写入**）：`dsh/dsh-home/profiles/biz/cordis.yml` 的 mtime 在 e2e 期间（18:39:34）被更新，但**内容不变**（仍为 4 行静态 `[]` 占位，`--check` 判 `unchanged`）。同理 `dsh/dsh-home/storages/session_projcache/sessions/*.json` 与 `dsh/dsh-home/sessions/` 下新增了本轮 7 个会话的记录——这是 DSH 按 profile 的 `session-persistence-jsonl` 配置（`dsh/profile/cordis.patch.yml:50–53`）自行落盘，属**运行期正常行为**，不是对产品代码/配置的修改。产品代码、评测集、历史 runs 均未被本代理改动。

---

## 7. 异常 / 阻塞 / 未验证项

### 7.1 异常（均已如实记录，不阻断）

1. **6017 health body 为空**：`/health` 返回 200 但 body 长度为 0。只能判「端口通」，无法从 body 取版本/模型名；模型名依据是 profile 配置（`moe-a3b`）与 e2e 实跑成功，而非 health 自述。
2. **19130 在本机不可达**（curl `000`）：符合预期——它是远端 SSH 端口。任何「本机 curl 19130」的检查都会失败，**不是**环境故障。
3. **18303 `/health` 返回 404**：WP12 GUI 是 uvicorn，未定义 `/health` 路由，根路径返回 200。不能用 `/health` 探测该 GUI 存活。
4. **S4 数字双口径冲突**：本机 summary 0.81 / blind 0.5 vs 转引 0.597 / 0.526，原始 `reports/summary_onepager.md` 已删。见 §4。
5. **部署 README 自检项数自相矛盾**（5 项 vs 7 项）。见 §5.3。
6. **E204 编号不可直接复算**：`experiment-log.md` 在 `C:/Users/ASUS/Desktop/workspace/tasks/`（**不在** agent开发项目 下），本轮未打开该文件；E204 只作为**编号锚点**记录，S1 数字本身已由 `_wp10_index/score/report.md` 原文复算（6/95、11/95）。

### 7.2 阻塞

**无。** 6017 健康、profile 存在且 `--check ok=True`、e2e 首跑即 pass，未触发「立即报告 blocked」条件。

### 7.3 未验证项（本轮范围外，留待后续）

| 项 | 状态 | 原因 |
|---|---|---|
| s3-eval 全量重跑（S1 100 / S2 50 / S3 71 / S4 21 / S5 30） | **未验证** | 任务明确要求「不要重跑 100 条全量」，只取现有基线 |
| e2e 复现性（baseline-02） | **未执行** | 首跑 pass，任务书仅要求失败时复跑 |
| 真实人审链路（GUI 上人工驳回/批准） | **未验证** | 属 WP12 GUI 验收，非本轮 e2e 范围 |
| 部署包在干净 Linux 上重装 | **未验证** | 只读核对包内容，未安装 |
| `mcp/` 是否应纳入部署包 | **未验证** | WP13 设计问题，本轮只记录「当前不在包内」 |
| DSH 作为唯一运行时的 API/GUI 路径 | **未验证** | 属后续改造，本轮仅取证接入前状态 |

---

## 8. 证据清单

| 文件 | 内容 |
|---|---|
| `_wp13_baseline/BASELINE.md` | 本文件 |
| `_wp13_baseline/env.txt` | health / 监听端口 / ssh 隧道命令行 / DSH 版本 / python / pytest 尾行 / setup_home --check 原文 |
| `_wp13_baseline/pytest.log` | `python -m pytest tests -q` 控制台全文 |
| `_wp13_baseline/pytest_elapsed.txt` | pytest 墙钟耗时 |
| `_wp13_baseline/e2e-baseline-01.log` | e2e 控制台全文（含最终 JSON 摘要与耗时） |
| `runs/e2e/baseline-20261201/baseline-01/` | e2e 自身生成的完整产物（`summary.json`、`events.ndjson`、`trajectory.ndjson`、`audit.ndjson`、`exec-audit.ndjson`、`approval-audit.ndjson`、`http.ndjson`、`mcp-*.ndjson`、`review_audit.ndjson`、`dsh/<label>/`、`final/`、`runtime/`） |

**只读引用（未复制、未修改）**：`deploy/README.md`、`deploy/bundle/checksums.txt`、`deploy/bundle/tree/`、`dsh/profile/cordis.patch.yml`、`dsh/dsh-home/profiles/biz/cordis.patch.yml`、`dsh/setup_home.py`、`C:\Users\ASUS\Desktop\agent开发项目\s3-eval\**`、`docs/office-business-contract.md`、`上线前五项关键工作-执行报告.md`、`验收/README.md`。

---

## 9. 复算方式（给下一个 Agent）

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1

# 1) 健康
curl.exe -s -o NUL -w "%{http_code}" http://127.0.0.1:6017/health        # 期望 200

# 2) DSH 版本
& 'C:\Users\ASUS\AppData\Local\Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd' --version   # 期望 0.2.2-rc.5

# 3) pytest
$env:PYTHONPATH='src'; python -m pytest tests -q                          # 期望 925 passed

# 4) e2e（约 2.5 分钟）
$env:PYTHONPATH='src'
python scenarios\e2e\run_e2e.py --engine dsh --scenario all --out runs\e2e\baseline-20261201 `
  --run-id baseline-01 --base-url http://127.0.0.1:6017 --model moe-a3b `
  --dsh-home "C:\Users\ASUS\Desktop\agent开发项目\harness-v1\dsh\dsh-home" `
  --dsh-profile biz --dsh-timeout 300

# 5) profile 检查（只读）
$env:PYTHONPATH='src'; python dsh\setup_home.py --check                  # 期望 ok=True
```

> e2e 复算注意：`--run-id baseline-01` 已存在，重跑请换 run-id（如 `baseline-01-recheck`），避免覆盖本轮证据；本轮**未**覆盖任何历史 runs。
