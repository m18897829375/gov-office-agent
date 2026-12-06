# WP2（E193）报告：产物人类可读化 + 真实审批台 + 观测/错配治理

> 结论先行：**五件事 + eval-v1 依赖迁移全部完成；`pytest` 0 failed、e2e mock 5/5、
> 审批台与产物可读性均 PASS。** eval-v1 已由用户有意删除，本仓库改为**内置校验工具**
> （只做输入/结构校验，不产出分数），评测由 `s3-eval` 真实评测集承担。详见 §1、§7、§12。

## 1. PASS/FAIL 总表

| # | 事项 | 结论 | 证据 |
|---|---|---|---|
| 1 | S1/S3 产物人类可读化（`content`=markdown，JSON 只在 `output`） | **PASS**（代码+单测） | §2、`tests/test_e193_human_readable.py`（4 passed） |
| 2 | 真实审批裁决通道（挂起→人工→回填）+ 一键登录 | **PASS** | §3、`_wp2_e193/console-proof.txt` |
| 3 | 预置 3 条待审 + 审批台常驻 | **PASS** | §4、`_wp2_e193/PENDING.md`、`_wp2_e193/seeded.json` |
| 4 | 并发 ingest 加锁/事务 | **PASS** | §5、`_wp2_e193/concurrency.txt` |
| 5a | heuristic join + ambiguous 消歧（真实 runs/e2e 数据） | **PASS** | §6a、`_wp2_e193/join-accuracy.txt` |
| 5b | S2 38 条错配逐条二分口径 + 评分护栏 | **PASS** | §6b、`_wp2_e193/s2-mismatch-table.md`、`s2-grounding-guard.txt` |
| A | `python -m pytest -q` 全绿 | **PASS** | **776 passed / 0 failed / 15 skipped**（当前树，E199 后；exit 0）；见 §7/§12.5 |
| B | e2e mock 5/5 exit 0 | **PASS** | `runs/e2e/e193-mock3/**/summary.json`：5/5、exit 0、无 `scores` 键 |
| C | 一键登录链接实测 | **PASS** | `console-proof.txt` [1][2] + 队列/按钮证据 [3][4] |
| D | 无新评测集/评分产物 | **PASS** | §13 清单；无新增 `*.jsonl` 评测集、无评分模块、未重建 eval-v1 |
| E | 产物可读性不回退 | **PASS** | `human-readable-e2e.txt`（S1/S3 首行 `#`）、`human-readable-proof.txt`（live 服务） |

## 2. 事项 1：S1/S3 产物人类可读化

**问题**：`scenarios/dsh_generator.py` 的 `_VALIDATE_JSON` 与步骤文本默认模型把场景 prompt
要求的整段 JSON 当 `content` 传进 `biz_draft_write`，`draft.md` 首行是 `{"`。

**改法（两道保险）**：

1. **提示词（主路径）**：`_CONTRACT_HEAD` 新增 "`content`（产物正文）与 `output`（结构化事实）
   必须分开" 表格；`_INITIAL_STEPS` / `_REVISE_STEPS` 明确 S1=`answer_md`、S3=`minutes_md`，
   JSON 只放 `output`；`_VALIDATE_JSON` 改为同时传 `content`（markdown）与 `output`（JSON）。
2. **服务端归一（兜底，确定性）**：`scenarios/business_tools.py` 的 `DraftWriteAdapter._humanize()`
   —— 当 S1/S3 的 `content` 仍是结构化 JSON 时，用
   `scenarios/validators.business_markdown()` 渲染 markdown 作为产物正文，并把该 JSON 合进
   `output`（模型按新提示词写 markdown 时本函数完全不改变行为）。
3. **渲染统一**：`validators.validate_s1` 的 `answer_md` 与 `_minutes_md` 都补了一级标题
   （`# 政策法规问答` / `# <会议标题>`），保证 `draft.md`/`final.md` 首行是 markdown 标题。
4. **e2e 断言同步**：`scenarios/e2e/run_e2e.py` 新增 `content_is_human_readable()`，并把它并入
   原第 4 条断言（保持 **5 条断言**不变，`len(assertions)==5` 的既有测试不受影响）：
   首行 `# ` 且全文不含 `{"`。

**证据**：`tests/test_e193_human_readable.py` 4 条（S3 JSON→markdown、S1 JSON→answer_md、
已是 markdown 不动、结构化识别按场景隔离）全部通过；运行中的审批台 3 条任务正文均无 `{"`
（`_wp2_e193/human-readable-proof.txt`，其中 S1/S2 是 fixture 演示稿，故首行标题字段仅作参考）。

**证据（本轮补齐）**：`runs/e2e/e193-mock3/**/runtime/artifacts/**/draft.md` —— S1 首行
`# 政策法规问答`、S3 首行 `# ××县2026年重点项目推进工作会议`，全部无 `{"`；
`S1.output.citation_check.ok=True` / `S3.output.consistency.ok=True` / `S2.output.format_check.ok=True`
（`_wp2_e193/human-readable-e2e.txt`）。

## 3. 事项 2：真实审批裁决通道 + 一键登录

### 3.1 L2 插件：`require_approval` 不再一律拒绝

`plugins/gov-approval/lib/index.js`：

- 未配置人审通道时**行为完全不变**：`reject(no_human_approver)`（fail-closed，既有 Node 测试与
  `decide.js` 未改）；
- 配置 `GOV_APPROVAL_HUMAN_URL` + `GOV_APPROVAL_HUMAN_TOKEN` 后：
  `POST /v1/approvals/deferred` 建挂起单 → 按 `GOV_APPROVAL_HUMAN_POLL_MS` 轮询
  `GET /v1/approvals/deferred/{id}` → `approved` 返回 `allowed-once`（DSH 侧回填后执行）；
  `rejected` → `human_rejected`；超时/`expired` → `timeout`；**通道 500/网络错误 → 
  `no_human_approver`（绝不放行）**。
- 审计新增：`approval-suspended` / `approval-timeout` / `approval-channel-error` 事件，
  主记录带 `approval_request_id` / `reviewer` / `human_channel`。

### 3.2 API：挂起单三端点（`api/app.py` + `api/store.py`）

| 方法 | path | 权限 | 语义 |
|---|---|---|---|
| POST | `/v1/approvals/deferred` | 任意已认证主体 | 登记挂起单（**不执行**工具） |
| GET | `/v1/approvals/deferred` | reviewer/admin | 审批台列表 |
| GET | `/v1/approvals/deferred/{id}` | requester 或 reviewer/admin | 插件轮询 |
| POST | `/v1/approvals/deferred/{id}/decide` | reviewer/admin，且 requester≠approver | 裁决；**不代执行** |

新表 `api_pending_defers`（CAS 更新，重复裁决 409）；`api/openapi.json` 追加这 3 条 path，
`tests/test_api_scenarios.py` 的 path 计数改为 `13 + len(SCENARIO_PATHS) + len(DEFERRED_APPROVAL_PATHS)`。

### 3.3 审批台一键登录

`web/app.js` 的 `applyKeyFromHash()`：`http://127.0.0.1:<port>/#key=<key>` 打开即写
`localStorage.gov_key` 并设为当前身份（`boot()` 第一步调用）。首页新增「网关审批（挂起）」
面板（列表 + 批准/驳回按钮，只调 `/v1/approvals/deferred*`）。

**生产禁用已在 `README.md` 与 `web/README.md` 显式标注**（URL 会进历史/代理日志/截图；生产走 SSO）。

**证据**：`_wp2_e193/console-proof.txt`
- [8] 建挂起单 201；[9] reviewer 列表 count=1；[10] 提交人自审 403；[11] reviewer 裁决 200
  `executed=false`；[12] 轮询 `status=approved approver=reviewer-01`；[13] 重复裁决 409。

## 4. 事项 3：3 条待审 + 常驻审批台

- 服务：`python scripts/web_server.py --port 18301 --engine fixture`（后台 job `pwsh-64a71abcbc404c75`，
  运行目录 `_wp2_e193/demo-run/`，日志 `_wp2_e193/server.log`；**未占用 51514 / 51992**）。
- 预置脚本：`_wp2_e193/seed_pending.py`（只走公开 API；S2 修订稿用 `draft→revise` 造 r2，
  **全程 0 次裁决**）。
- 结果：`task-0001`（S2 r1，待驳回）/ `task-0002`（S2 r2，待批准）/ `task-0003`（S1 r1，待批准），
  提交人 `clerk-01`，队列 `status=pending_review` 返回 3 条；`allowed_actions=["approve","reject","timeout"]`；
  clerk 读队列/裁决均 403 且状态不变（`console-proof.txt` [3]–[7]）。
- 一键链接与身份键名见 `_wp2_e193/PENDING.md`。

## 5. 事项 4：obs ingest 并发写库

`obs/store.py`：

- 新增进程内 `_WRITE_LOCK` + `with_write_retry()`（锁冲突指数退避、upsert 额外重试
  `IntegrityError`："查不到→插入"并发撞主键回滚重试走合并分支）；
- 四个写入口（`upsert_span` / `upsert_link` / `add_metric` / `add_event`）全部走重试包装；
- PRAGMA：`busy_timeout 5000 → 30000`、`synchronous=NORMAL`、`foreign_keys=ON`。

**对照表（`_wp2_e193/concurrency.txt`，8 写者并发导入 `runs/e2e/chk-mock-01`）**

| 场景 | 写者 | 耗时 s | obs_spans | obs_links | integrity_check | 重复 span | 锁错误 |
|---|---:|---:|---:|---:|---|---:|---:|
| 单写者基线 | 1 | 4.36 | 119 | 11 | ok | 0 | 0 |
| 并发写入 | 8 | 4.76 | 119 | 11 | ok | 0 | 0 |

内容哈希（spans/links/events/metrics）逐项相同；8 个写进程 exit 0。**总判定 PASS**。

## 6. 事项 5：join 与错配治理

### 6a. heuristic join + ambiguous（真实 `runs/e2e/d3-dsh-001`）

`_wp2_e193/join_accuracy.py` 跑三轮真实 ingest（只改输入证据，不改 join 逻辑）：

| 轮次 | 输入改造 | 写调用 | exact | heuristic | unmatched |
|---|---|---:|---:|---:|---:|
| A | 原样（带 DSH 令牌） | 20 | 14 | 0 | 0 |
| B | 抹掉 DSH 令牌与幂等键 | 34 | 0 | 14 | 14 |
| C | B + journal 孪生行（同工具同 task 同 start_ns） | 37 | 0 | 13 | 18 |

| 分支 | 命中 | 正确 | 正确率 |
|---|---:|---:|---:|
| exact | 14 | 14 | **100%** |
| heuristic | 14 | 14 | **100%**（以 A 轮 exact 为真值） |
| ambiguous | 3 行落 ambiguous 证据 | 被猜成 exact/heuristic 的 **0** | 不猜即正确 |

### 6b. S2 38 条材料错配

- `_wp2_e193/s2-mismatch-table.md`：**38 条逐条**给出「材料标题/文号 vs 金标文号 → 错配类型 →
  补配对材料 or 改「依据文号起草」→ 依据」。判定规则：金标正文自带依据文号 → 补料；
  已按 `s2-pairing-v1.1.md` 配上的 15 条 → 保留；同标题不同版本 → 补配对（对齐版本）；
  金标无依据文号且材料异事项 → 改「依据文号起草」（只校验文号格式与自洽）。
- `_wp2_e193/s2-grounding-guard.txt`：新增护栏判据
  `has_material AND citations 非空 AND basis_hit 为空 AND own_pcode_matches_provenance=false
  → material_mismatch, r_cite := 0`。在 `agent-score-s2-v1.2.jsonl` 上重算：
  **全 1.0 的条数 18 → 5**，18 条被判定「照抄错配材料」，引用维度不再给分。

## 7. pytest（eval-v1 删除后：0 failed）

| 时点 | passed | failed | skipped | 说明 |
|---|---:|---:|---:|---|
| 改动前基线（本机实测） | 766 | 7 | 15 | 已含 E193 新增 4 条测试；7 failed 全部由已删 `eval-v1 score.py not found` 引起（更早的裸基线为 762/7/15） |
| **改动后（当前树，E199 后）** | **776** | **0** | 15 | **0 failed、exit 0**；E199 追加 3 条测试（2 条 S2 装配 + 1 条 output 通道） |

- eval-v1 目录**由用户有意删除、不恢复**；此前 7 条 `ValidatorError` 失败已由内置校验工具解除
  （见 §12）。E181 记录的历史 passed 数（含 eval-v1 时期）**不可与本轮数字混用**。
- 现状：`python -m pytest -q` → `776 passed, 15 skipped`，exit 0（当前树，E199 后）；
  `python scenarios/e2e/run_e2e.py --engine mock --scenario all --out runs/e2e/e193-mock3` → exit 0、5/5。
- **不需要**恢复 eval-v1：本仓库已不依赖它（`grep -r EVAL_V1_DIR` 无命中）。
- 15 条 skip 是既有的条件跳过（环境/可选依赖），本轮**未新增**任何 skip/xfail。

## 8. 备份、回滚与 mtime

- 改动前原件：`_wp2_e193/backup/<原相对路径>`（16 个文件，含 `scenarios/`、`obs/`、`api/`、
  `web/`、`plugins/`、`README.md`）。
- 指纹：`_wp2_e193/mtime-before.txt` / `mtime.txt` / `mtime-diff.txt`（路径、字节数、sha256、mtime）。
- 未改动：`obs/ingest.py`（锁加在 `obs/store.py`）、`plugins/gov-approval/lib/decide.js`
  （保留 fail-closed 纯判定）、`scenarios/README.md`。
- 回滚（PowerShell，逐文件覆盖；**先在备份上确认路径**）：

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1
Get-ChildItem _wp2_e193\backup -Recurse -File | ForEach-Object {
  $rel = $_.FullName.Substring((Resolve-Path _wp2_e193\backup).Path.Length + 1)
  Copy-Item $_.FullName (Join-Path $PWD $rel) -Force
}
```

## 9. 已知边界与风险

1. **挂起通道的超时语义（fail-closed）**：人工等待上限 `GOV_APPROVAL_HUMAN_TIMEOUT_MS`
   （默认 120s）超时 → `reject(timeout)`；轮询/建单 HTTP 失败 → `reject(no_human_approver)`；
   DSH 侧 `allowed-once` 只在**明确 approved** 时返回。挂起单在超时后仍留在库里为
   `pending`（审批台可继续看到），但该次调用已拒绝 —— 需要人工在 DSH 侧重跑，
   系统不会自动重放。
2. **审批台不代执行**：批准只改挂起单状态，执行发生在 DSH 侧回填后；因此不存在
   "从控制台重放工具调用"的路径。
3. **一键登录是演示后门**：`#key=` 把明文 key 放进 URL；仅本地演示，生产禁用（已在 README 标注）。
   非该 session 的 `GOV_API_DEV_SUBJECT` 路径未启用。
4. **e2e 不再自算分数**：`summary.json` 没有 `scores`，只有闭环事实与结构门禁结论；
   评分一律看 `s3-eval` 的真实评测集，两者不可比。
5. **S2 38 条判定是"口径表"不是"已补料"**：38 条里 15 条已在 v1.1 配过，其余 23 条的
   "补配对材料"需要联网抓原文（本次无外网抓取）；表里给的是**决定 + 依据**，不是已配好的数据。
6. **评分护栏只改引用维度**：`r_cite` 归零、不动要素/数字/结构；它区分"材料内自洽"与
   "与金标依据一致"，要恢复 1.0 必须先补料或改任务口径。
7. **fixture 演示稿**：审批台 3 条任务用 `FixtureGenerator`（不依赖 6017/eval-v1），
   正文是合成样例；S1 演示稿的首行不是 `#` 标题（fixture 不经过 validators），
   但**不含 JSON**，符合"人类可读"。

## 10. 复核命令
```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1
$env:PYTHONPATH='src'

# 1) 全量测试（改前基线 766 passed / 7 failed / 15 skipped，7 条由已删 eval-v1 引起；
#    当前树 E199 后应为 776 passed / 0 failed / 15 skipped）
python -m pytest -q

# 2) 审批台（后台已起，勿关；端口 18301）
python _wp2_e193/verify_console.py --base http://127.0.0.1:18301
curl.exe -s -H "Authorization: Bearer reviewer-key" "http://127.0.0.1:18301/v1/scenarios/reviews?status=pending_review"

# 3) 产物人类可读
python _wp2_e193/prove_readable.py --base http://127.0.0.1:18301
python -m pytest -q tests/test_e193_human_readable.py

# 4) 并发 ingest
python _wp2_e193/ingest_concurrency.py --run-dir runs/e2e/chk-mock-01 --writers 8

# 5) join + 错配
python _wp2_e193/join_accuracy.py
python _wp2_e193/s2_mismatch.py
```

## 11. 改动文件清单（文件 · 理由）

| 文件 | 改动 | 理由 |
|---|---|---|
| `scenarios/validators.py` | 新增 `business_markdown()`；S1 `answer_md` / S3 `_minutes_md` 加一级标题 | 产物正文统一成人类可读 markdown，且只保留一套渲染规则 |
| `scenarios/business_tools.py` | `_structured_json()` + `DraftWriteAdapter._humanize()` | DSH 模型即便仍把 JSON 塞进 `content`，服务端确定性归一到 markdown，JSON 留在 `output` |
| `scenarios/dsh_generator.py` | `_CONTRACT_HEAD` 增 content/output 分工表；`_INITIAL_STEPS`/`_REVISE_STEPS`/`_VALIDATE_JSON` 改口径 | 从源头（提示词）要求模型写 markdown 正文 |
| `scenarios/e2e/run_e2e.py` | `content_is_human_readable()`；并入第 4 条断言（仍是 5 条） | e2e 断言与"人类可读"口径同步 |
| `plugins/gov-approval/lib/index.js` | `humanChannel()` + `awaitHumanDecision()`；require_approval 挂起→轮询→回填；审计字段 | 真实人工裁决通道；未配置时行为不变（fail-closed） |
| `api/app.py` | 4 个 `/v1/approvals/deferred*` 端点（建单/列表/轮询/裁决） | 审批台的持久化与权限（自审 403、重复裁决 409、不代执行） |
| `api/store.py` | `api_pending_defers` 表 + `defer_put/get/decide/list`（CAS） | 挂起单持久化与并发安全裁决 |
| `api/scenarios.py` | `DEFERRED_APPROVAL_PATHS`；`status=pending_review` 归一为 `pending` | 契约计数有单一来源；对外状态名与状态机一致 |
| `web/app.js` | `applyKeyFromHash()`；`loadDefers()/decideDefer()`；`refreshIndex` 并入 | 一键登录 + 网关审批面板 |
| `web/index.html` | 新增「网关审批（挂起）」卡片 | 审批台可视化 |
| `web/README.md`、`README.md` | 一键登录与挂起通道说明，标注**生产禁用** | 演示后门必须有边界说明 |
| `api/openapi.json` | 追加 3 条 `/v1/approvals/deferred*` path | 契约文件与运行时一致 |
| `tests/test_e193_human_readable.py` | 新增 4 条 | 锁住"content=markdown / JSON 只在 output" |
| `tests/test_api_scenarios.py`、`test_api_budget.py`、`test_web_contract.py` | path 计数改为 `13 + 场景 + DEFERRED` | 契约新增 3 条 path 的显式记账（不是放宽断言） |
| `obs/store.py` | 写锁 + 重试 + PRAGMA | 并发写库无损坏、无重复 |

**未改**：`obs/ingest.py`（锁下沉在 store）、`plugins/gov-approval/lib/decide.js`（保留纯判定与
`no_human_approver` fail-closed）、`scenarios/README.md`、`s3-eval/**`、`compliance-v1/**`、
`workspace/tasks/experiment-log.md`。

## 12. eval-v1 删除后的依赖迁移（E193 收口）

### 12.1 原依赖

- 路径：`C:\Users\ASUS\Desktop\workspace\eval-v1\scripts\score.py`（`GOV_EVAL_V1_DIR` 可覆盖）。
- 方式：`importlib.util.spec_from_file_location()` 运行时加载，`sys.dont_write_bytecode=True`
  避免在外部目录写 `__pycache__`。
- 用到的 6 个函数：`norm` / `coverage` / `deadline_hit` / `det_policy` / `det_draft` / `det_minutes`。
- 该目录由用户于 2026-11-30 **有意删除**（不恢复）。后果：7 条 pytest 失败、e2e `POST
  /v1/scenarios/tasks` 500（`ValidatorError: eval-v1 score.py not found`）。

### 12.2 删了什么

| 删除项 | 位置 |
|---|---|
| `EVAL_V1_DIR` / `DEFAULT_EVAL_V1_DIR` / `eval_v1()` / `_EVAL_MODULE`（加载器）与 `importlib`/`os`/`sys`/`Path` 导入 | `scenarios/validators.py` |
| `det_policy` / `det_draft` / `det_minutes`（**评分 grader**，不再实现、不再导出） | `scenarios/validators.py` 与 `__all__` |
| `det_draft` 调用点（`format_structure` 改为内置 `format_detail`） | `scenarios/validators.py` |
| e2e 内嵌评分证据块（`scores = {"S1": det_policy(...), ...}`）与 `summary["scores"]` 键 | `scenarios/e2e/run_e2e.py` |
| 3 处 `det_*` import | `scenarios/e2e/run_e2e.py` |

### 12.3 内置了哪些工具（纯校验，不产出分数）

| 工具 | 口径 |
|---|---|
| `norm(text)` | HTML 实体 unescape + 全角空格/NBSP 归一 + 空白压缩 + 小写；**文本比较**用 |
| `coverage(needle, haystack)` | needle 的字符二元组在 haystack 中的覆盖率（0–1）；结构断言用 |
| `deadline_hit(deadline, out)` | 先逐字，再把中文日期（`二〇二六年十二月十日`）/`YYYY年M月D日`/ISO 折叠成 `YYYY-MM-DD` 比对 |
| `format_detail(text)` | 四要素布尔：`title` / `receiver` / `date` / `sign`，**口径 = `scenarios/contracts/S2.schema.json#/$defs/FormatDetail`** |
| `format_structure(text)` | `{ok: all(detail.values()), detail}`；`validate_s2` 的 `format_check` 直接用它 |
| 三场景门禁 | `validate_s1`（引用逐字）/ `validate_s2`（要素/联系方式/结构）/ `validate_s3`（参会人/责任人/期限/决议）保持原语义 |

`ValidatorError` 名称保留（既有调用方的 `except` 兼容），docstring 已改写为：
「eval-v1 已于 2026-11-30 删除；本模块的校验工具为 harness 自身实现（输入/结构校验，不产出评测分数）」。

### 12.4 e2e 评分证据如何移交 s3-eval

- `run_e2e.py` **不再自算任何分数**：`summary.json` 里没有 `scores` 键；证据只保留闭环事实
  （任务/审批/审计/轨迹/双链/写调用计数）与**结构门禁结论**
  （`tasks[].format_check` / `tasks[].consistency` / `tasks[].citation_check`）。
- **5 条闭环断言一条未减**（`final_only_after_approved`、`review_decision_audited_and_trajectory`、
  `restore_parent_and_audit`、`one_write_one_tool_call_one_trajectory`（含 S1/S3 人类可读检查）、
  `s1_citations_verbatim`）。
- 评分分工：**s3-eval 的真实评测集承担评分**（S1 73 条 / S2 50 条 / S3 71 条），
  另以 agent 执行错误回归集（如 `s3-regression-set.jsonl` 27 条）覆盖执行面。
- **声明**：本目录内置的 `norm/coverage/deadline_hit/format_detail` 是**输入/结构校验工具**，
  **不构成评测口径、不与历史分数可比**；历史
  `S1/S2/S3 PRD.md` 与 `FINAL-REPORT.md` 里的 `det_*` 数字按 2026-11-27 当时口径原样保留。
- 本轮**没有新建任何评测集 / 评分模块 / eval-v1 重建目录**（新增文件清单见 §13）。

### 12.5 测试对齐（无 skip / 无 xfail / 无删例）

| 原断言 | 现断言 |
|---|---|
| `summary["scores"]["S2"]["format_ok"] == 1` | `"scores" not in summary` + `summary["tasks"]["S2"]["format_check"]["ok"] is True` + `detail == {title,receiver,date,sign 全 True}`（指向 S2 契约的 `FormatDetail`） |
| 7 条 `ValidatorError` 失败 | 随内置工具落地自动转绿（未改测试断言） |

新增测试仅 `tests/test_e193_human_readable.py`（4 条，上一轮已交付），本轮未新增测试文件。

## 13. 本轮（收口）新增/改动文件清单

| 文件 | 新增/改动 | 用途 |
|---|---|---|
| `scenarios/validators.py` | 改 | 去外部依赖；内置 `norm/coverage/deadline_hit/format_detail/format_structure`；删 grader |
| `scenarios/e2e/run_e2e.py` | 改 | 删 `det_*` import 与 `scores` 块；`summary` 去掉 `scores`，补 `format_check`/`consistency` 结构证据 |
| `tests/test_scenario_pipeline.py` | 改 1 处断言 | 评分断言 → 结构断言 + `"scores" not in summary` |
| `scenarios/README.md` | 改 | 现行实现说明改为"校验工具内置、评分外置"；历史文档口径声明 |
| `scenarios/contracts/S1|S2|S3.schema.json` | 改 description | 契约描述不再指向已删除的 eval-v1；S2 的 `FormatDetail` 即 `format_ok` 口径来源 |
| `_wp2_e193/check_artifacts.py` | 新增 | 校验 e2e 产物：S1/S3 首行 markdown 标题、无 `{"`；S2 只查无 JSON 片段 |
| `_wp2_e193/tools-openapi-merge.py` | 新增 | 把新增 3 条 `/v1/approvals/deferred*` 合并进 `api/openapi.json`（一次性工具） |
| `_wp2_e193/tools-docpatch.py` | 新增 | 批量替换 contract 描述与 README 实现说明（一次性工具） |
| `_wp2_e193/backup2/` | 新增 | 本轮改动前的原件（8 个文件） |
| `_wp2_e193/mtime-before2.txt` / `mtime2.txt` / `mtime-diff2.txt` | 新增 | 本轮 mtime/sha256 对照 |
| `_wp2_e193/pytest.txt` / `pytest2.txt` | 新增 | 全量测试输出（0 failed） |
| `_wp2_e193/e2e-mock3.log` / `human-readable-e2e.txt` | 新增 | e2e 5/5 证据与产物可读性证据 |
| `runs/e2e/e193-mock3/` | 新增（证据） | 本轮 e2e 证据目录（断言 5/5，无 scores） |

**没有任何文件是评测集/评分产物**：本轮没有新增 `*.jsonl` 评测集、没有新增评分模块、
没有重建 eval-v1；`_wp2_e193/*.py` 全部是**取证/一次性迁移工具**，不参与线上路径。
