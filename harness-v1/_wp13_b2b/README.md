# WP13-B2B 证据：去步骤脚本 + 服务端状态前置 + 3 场景 × 5 轮 e2e（收口版）

本目录是 **B2B**（含 lead 授权的收口）的现场证据。数字都能用 §5 的命令复算。

**结论**：最终代码上 **5 轮 e2e 全部 6/6**（`b2b-e2e-03/04/06/07/08`，均 `engine=dsh`、
`mock=false`、7 会话、三场景 final）；全量 pytest **992 passed / 0 failed / 0 skipped**，
**真实 exit code = 0**。历史轮 `01/02`（prompt 缺陷导致 DSH `MALFORMED_RESPONSE`）与 `05`
（修前计量口径）**保留不删**，原因见 §4。

## 1. 改了什么

| 文件 | 改动摘要 |
|---|---|
| `scenarios/dsh_generator.py` | 删 `_INITIAL_STEPS` / `_REVISE_STEPS` / `_VALIDATE_*`（编号步骤脚本）；prompt 改为**意图级**：`skill` 载入岗位技能 → `biz_read_context` 读 `contract`/`allowed_tools` → 工具顺序由模型决定；保留场景产出要求/材料、`_dsh` 令牌、task_id/revision/stage/assemble、驳回意见/上一版、业务契约；新增 `SKILL_BY_SCENARIO` 与 `meta_extra.skill` |
| `scenarios/business_tools.py` | 新增**服务端状态前置**：`_assert_can_write(tool=…)`（新建初稿只在 `draft`；修订只在 `draft`/`rejected`）与 `_assert_can_submit`（有 revision + `validation.ok=true` + S1 `citation_check.ok=true`）；违反 → `StateConflict` → API **409**（不 500），message 指路该换哪个工具 |
| `mcp/business_server.py` | 三个写工具 description 写明状态前置；`CONTRACT` 增 `write_preconditions`；`biz_read_context(task_id)` 任务视图去掉 `input`/`head.content`/`head.output`（§4.1 证据） |
| `scenarios/e2e/run_e2e.py` | **收口**：`_write_accounting` 的 1:1 只比对**非 `dedup_hit`** 的 `kind=tool_call` 轨迹；`detail` 并列 `tool_calls / trajectory_tool_call / dedup_trajectory`，并改写断言 3 的 `caliber`（幂等重放只记一行 `tool_calls` + 1 条 dedup 轨迹，不算第二次业务写）。业务断言 1/2/5/6 与网关记账未动 |
| `tests/test_dsh_generator.py` | 不再断言编号步骤；断言 skill 名/`allowed_tools`/无“必须按顺序”/无“1. 调”；`parse_contract` 改从 `stage = "…"` 解析；假 DSH 按新契约传 `output`、只在 `validation.ok` 时提交 |
| `tests/test_business_mcp.py` | +9 例：写工具在 `pending_review`/`rejected`/`approved`/`final` 409、修订在 `pending_review` 409、提交缺 revision / `validation.ok=false` / S1 引用未核验 409、任务视图去重、contract 新键、**幂等重放计量**（1 行 `tool_calls` + 1 条业务轨迹 + 1 条 dedup 轨迹，且 `_write_accounting` 判通过） |
| `tests/test_policy_opa.py` | 收口附带：OPA 测试替身的 `do_POST` 补 catch `ConnectionAbortedError`（Windows WinError 10053）。之前它会冒 `Exception occurred during processing of request` 到 stderr，看起来像失败，实际是收尾噪声（§6） |
| `dsh/profile/cordis.patch.yml` | 只改第 183–184 行注释：“执行顺序归任务书”→“顺序由模型按 skill/allowed_tools 决定；状态前置在服务端”；随后 `python dsh/setup_home.py` 同步到 `dsh/dsh-home`（`--check` → `ok=true`） |
| `scenarios/README.md` | 新增 §4.1（去步骤脚本、模型自主选工具、服务端前置、e2e 计量口径）；目录表补两文件 |
| `mcp/README.md` | 新增“契约块与 `allowed_tools`”“服务端状态前置”两节 |
| `dsh/README.md` | §8 任务书描述改“意图级”；§7.5 改“顺序由模型决定、状态前置在服务端” |

未改：`deploy/**`、`dsh/skills/**`、`api/**`、`src/**`、历史 runs/评测集。

## 2. prompt 与状态前置（口径）

### 2.1 prompt 关键段（节选）

```text
## 先取岗位知识与工具面（各一次；之后由你自己决定顺序）
- 技能：调 `skill`，`name = "s2-doc-draft"`。技能是**知识**，不含执行顺序。
- 上下文：调 `mcp__business__biz_read_context`（带 `task_id`），读 `contract` 与
  `allowed_tools`（当前状态下可用的**写**工具，按人审状态机派生）。
- 先落稿还是先校验、要不要重读状态、何时提交，由你按 `allowed_tools` 与工具的真实返回决定；
  本任务书**不给编号步骤**。
- 参数必须是合法 JSON；引用任务用 `task_id`，不要内联整份 `input`；修订字段是 `new_revision`。

## 本轮参数
    task_id  = "task-0001"
    revision = 1
    stage    = "initial"        # 或 revise
    assemble = false
    _dsh     = {"session_id": "…", "call_id": "task-0001:r1"}

## 这一轮是新稿还是修订
revise 轮只能 `biz_revision_revise`，不要用 `biz_draft_write` 新建初稿（服务端也会 409）。

## 交付到哪一步
- 落稿后提交；提交前置由服务端强制：最近一版 `validation.ok = true`；校验不通过就不要提交。
- S2 只写正文时，装配块缺失导致的 `ok=false` 是**预期**的：不要改成全稿、不要补联系方式、
  不要反复重写或反复提交同一版。
```

契约段保留：AI 只起草、无 `biz_finalize`/`approve`、不得编造（文号/条款/数字/金额/电话/时限/人名）、不得绕开业务工具（无 shell/web/文件写）、S1 逐字引用或拒答、S2 只写正文、S3 决议人工确认/责任人在名单/期限可解析。**已删**：“1. 调 X”“2. 调 Y”“必须按顺序”“只能使用下面 6 个工具”“禁止调用 6 个之外”。

### 2.2 服务端状态前置（`scenarios/business_tools.py`）

| 动作 | 允许状态 | 额外条件 | 违反时 |
|---|---|---|---|
| `biz.draft.write` | 仅 `draft` | — | 409；`rejected` → “修订请用 `biz_revision_revise`”，其余“当前状态不可写” |
| `biz.revision.revise` | `draft`/`rejected` | — | 409（`pending_review`/`approved`/`final` 不可修订） |
| `biz.draft.submit` | 可提交状态 | 有 revision；`validation.ok=true`；S1 还要 `citation_check.ok=true` | 409（缺 revision / 未过校验 / 引用未核验，message 各异） |
| `finalize` | — | — | 工具不存在（e2e 探针 `unknown_tool`） |

前置拒绝不进网关：不产 `tool_calls` 行/journal/产物；MCP 仍记一条 `http_status=409` 的 links。**任何分支不 500**。前置只作用于工具路径；旧 `POST /submit`（不带 gateway）仍是“交人审”的人工动作（S2 未装配首稿依赖它）。

## 3. 最终代码的 5 轮 e2e（全部 6/6）

| run_id | result | 断言 | 耗时 s | 会话 | 工具调用 | skill 加载 | 409 | dedup 轨迹 |
|---|---|---|---|---|---|---|---|---|
| b2b-e2e-03 | **pass** | 6/6 | 149.44 | 7 | 48 | 7/7 会话 | 2 | 0（修前计量，0 dedup 两种口径都过） |
| b2b-e2e-04 | **pass** | 6/6 | 174.20 | 7 | 56 | 7/7 会话 | 1 | 0（同上） |
| b2b-e2e-06 | **pass** | 6/6 | 187.89 | 7 | 57 | 7/7 会话 | 1 | 0 |
| b2b-e2e-07 | **pass** | 6/6 | 156.55 | 7 | 50 | 7/7 会话 | 1 | **1**（S2 修订同 args 重放：2 行 `tool_calls` + 2 条业务轨迹 + 1 条 dedup，1:1 判过） |
| b2b-e2e-08 | **pass** | 6/6 | 168.59 | 7 | 56 | 7/7 会话 | 2 | 0 |

- 每轮都是 `engine=dsh`、`mock=false`、7 个 DSH 会话、三场景走完
  `draft → submit → reject → revise → approve → final`；`final == 最后一次 approve 的
  revision`，每场景都有 `source=revised` 的 revision（`e2e-summary.json → revision_sources`）。
- `skill` 在每个会话都被调用，且名字与场景一致（`s1-policy-qa` / `s2-doc-draft` /
  `s3-minutes`；`e2e-summary.json → skill_calls`）。
- 每轮 409 都是同一条业务前置：S2 正文模式未装配稿提交 → `validation.ok != true`
  （模型随后重写/放弃；e2e 由人工 HTTP 提交再驳回）。逐条在
  `e2e-summary.json → sessions[].conflicts_409`。
- final 产物没有输入之外的电话/文号（`final_checks.fabricated_phone/doc_no` 全空）；
  S2 电话只来自要素表（`0871-12345678`）；S1 引用为 `doc-pq-001#第八条` 逐字片段。
- **`b2b-e2e-07` 是计量修复的现场证据**：同 args 的 `biz.revision.revise` 重放真的发生了，
  新口径下断言 3 通过（旧口径会判负，即 `b2b-e2e-05` 的失败）。

### 3.1 `_write_accounting` diff（口径变化）

```diff
-            records = [
-                row
-                for row in read_trajectory(rt.trajectory.path, task_id=task_id)
-                if row.get("kind") == "tool_call" and row.get("tool") == tool
-            ]
-            per_task[tool] = {
-                "tool_calls": len(rows),
-                "trajectory_tool_call": len(records),
-                "ok": len(rows) == len(records),
-            }
+            trajectory = [
+                row
+                for row in read_trajectory(rt.trajectory.path, task_id=task_id)
+                if row.get("kind") == "tool_call" and row.get("tool") == tool
+            ]
+            dedup = [row for row in trajectory if row.get("dedup_hit") is True]
+            records = [row for row in trajectory if row.get("dedup_hit") is not True]
+            per_task[tool] = {
+                "tool_calls": len(rows),
+                "trajectory_tool_call": len(records),
+                "dedup_trajectory": len(dedup),
+                "ok": len(rows) == len(records),
+            }
```

断言 3 的 `caliber` 同步写明：“1:1 只比对 `tool_calls` 行数 == 非 dedup 轨迹条数；
幂等重放只记一行 `tool_calls` + 1 条 `dedup_hit=true` 轨迹，不当作第二次业务写
（dedup 轨迹单列在 `dedup_trajectory`）”。业务断言 1/2/5/6 与网关记账未动。

锁定测试：`tests/test_business_mcp.py::test_idempotent_replay_is_one_write_one_business_one_dedup_trajectory`
（同 args 连调两次 → `tool_calls=1`、业务轨迹=1、dedup 轨迹=1、`_write_accounting.ok=True`）。

## 4. 历史轮（保留，不删）

| run_id | result | 断言 | 耗时 s | 会话 | 工具 | skill | 409 | 失败原因 |
|---|---|---|---|---|---|---|---|---|
| b2b-e2e-01 | **fail** | —（崩溃早于断言） | 192.12 | 6 | 48 | 6/6 | 4 | S1 修订会话 `exit_code=1`：`MALFORMED_RESPONSE`（`biz_draft_validate` 参数 JSON 第 896 字符）——模型把整份 `input` 内联 |
| b2b-e2e-02 | **fail** | —（崩溃早于断言） | 72.33 | 3 | 20 | 3/3 | 1 | S3 初稿会话 `exit_code=1`：`MALFORMED_RESPONSE`（`biz_draft_write` 参数 JSON 第 1224 字符），同因 |
| b2b-e2e-05 | **fail** | 5/6 | 172.00 | 7 | 56 | 7/7 | 2 | 修前计量：`biz.revision.revise` 同 args 重放 → 1 行 `tool_calls` + 2 条轨迹，旧 1:1 判负；业务链 1/2/4/5/6 全过 |

### 4.1 01/02 的根因与修复（不加回步骤脚本、不放宽校验）

不是 skill 不足、不是状态前置错，而是**模型把整份 `input` 抄进工具参数**，长 JSON 生成坏了，
被 DSH 判 `MALFORMED_RESPONSE` 直接终止会话（不是业务 409）。修法：

1. prompt 明确“任务已建好、只用 `task_id`，不要传 `scenario`/`input`”“参数必须合法 JSON”；
2. `biz_read_context(task_id)` 不再重复返回 `input` / `head.content` / `head.output`
   （任务书已给；重复返回是诱导）；
3. 写工具 description 写明“任务已存在时只传 task_id”。

修复后 03/04/06/07/08 五轮都没有再出现 `MALFORMED_RESPONSE`。

## 5. 复算

**全量回归（最终代码）**：`992 passed / 0 failed / 0 skipped`，119.19 s，**真实 exit code = 0**
（`cmd /c "python -m pytest tests -q > log 2>&1"` 后取 `$LASTEXITCODE`；日志
`b2b-pytest-final3.log`，stderr 里 `Exception occurred during processing of request` 计数 = **0**）。

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1
$env:PYTHONPATH='src'

# 1) 全量回归（用 cmd /c 记真实 exit code，避免 PowerShell 管道 | Tee 的包装噪声）
cmd /c "python -m pytest tests -q > _wp13_b2b\b2b-pytest-final3.log 2>&1"
echo $LASTEXITCODE

# 2) e2e（每轮一条；--run-id 不同；证据落在 runs/e2e/b2b-20261201/<run-id>/）
python scenarios\e2e\run_e2e.py --engine dsh --out runs\e2e\b2b-20261201 --run-id b2b-e2e-0N

# 3) 汇总（只读；生成本目录 e2e-summary.json / e2e-table.md / e2e-tool-sequences.md）
python _wp13_b2b\summarize_e2e.py --root runs\e2e\b2b-20261201
```

## 6. stderr 噪声说明（lead 问的那条）

`Exception occurred during processing of request from ('127.0.0.1', …)` **不是测试失败，是测试替身
收尾噪声**：`tests/test_policy_opa.py` 的 OPA stub 用 `ThreadingHTTPServer`，超时用例里客户端
（`httpx`/OPA 客户端）先断开，服务端 `self.wfile.write(raw)` 抛
`ConnectionAbortedError: [WinError 10053]`；原代码只 catch `BrokenPipeError/ConnectionResetError`，
于是 `socketserver.handle_error` 把 traceback 打到 stderr。它不影响断言（同一轮 pytest 仍
`passed`），但会让 `2>&1 | Tee-Object` 的 PowerShell 包装出 `NativeCommandError`，
**看起来像 exit 1**。

收口时已修（`tests/test_policy_opa.py` 补 catch `ConnectionAbortedError`）：
- 修前探针：`pytest-stderr-noise-before.log`（含完整 traceback，指向 `test_policy_opa.py:61`）；
- 修后探针：`pytest-stderr-noise-after.log`（0 条）；
- 最终全量：`b2b-pytest-final3.log` 里该字符串计数 = 0，真实 exit code = 0。
- 历史上 `b2b-pytest-lead.log`（lead 那次 `Tee-Object` 运行）里的同一条消息即此噪声。

## 7. 本目录文件

| 文件 | 内容 |
|---|---|
| `b2b-pytest.log` / `b2b-pytest-final.log` / `b2b-pytest-final2.log` | 改动过程与收口前的全量回归 |
| `b2b-pytest-final3.log` | **最终代码**全量回归（992 passed，真实 exit code 0） |
| `pytest-stderr-noise-before.log` / `pytest-stderr-noise-after.log` | §6 噪声的修前/修后探针 |
| `b2b-e2e-0N.log` | 每轮 e2e 控制台输出（01/02 失败轮含 traceback；DSH 原文在 `runs/.../dsh/<label>/stderr.log`） |
| `e2e-failures.md` | 历史失败逐字证据（两次 `MALFORMED_RESPONSE` + 05 旧口径计数与重复 links） |
| `e2e-summary.json` | 8 轮全量：result/断言/耗时/会话/工具/skill 调用/409 明细/dedup 轨迹/revision 来源/final 摘要与电话文号核对/逐会话工具序列 |
| `e2e-table.md` / `e2e-tool-sequences.md` | 上面 JSON 的两张人读表 |
| `summarize_e2e.py` | 只读汇总脚本 |

> 每轮 final 正文在 `runs/e2e/b2b-20261201/<run-id>/final/*.md`（不复制，避免两份事实漂移）；
> `e2e-summary.json → final_checks` 记了每份 final 的 sha256、首行、电话/文号与“是否来自输入”。

## 8. 未做 / 待交接

- S2 正文模式仍可能让模型先试提交、拿 409 再重写（06/07/08 各 1–2 次 409，多 1 版）；
  不影响状态/产物，prompt 已写“预期失败、不要反复提交”，未再加强。
- 未做真实数据、未改部署包、未重跑 Linux 侧。
- `b2b-pytest-lead.log` 是 lead 那次运行的日志（原样保留，未改名/未删）。
