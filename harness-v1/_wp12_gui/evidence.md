# WP12 证据索引（`_wp12_gui/`）

> 任务：让审批台 GUI 点「新建任务」时**真的拉起一次 DSH headless 会话**（本地 vLLM
> `moe-a3b` + `mcp/business_server.py` 的 6 个业务工具），并在任务详情里**显示这次 DSH
> 会话的证据**。
> 采集时间：2026-12-01 18:02–18:20（Asia/Shanghai）｜环境：Windows / Python 3.11.8 /
> 本机 GPU 6017 `/health` 200 / DSH `0.2.2-rc.5`。

## 1. 目录

```text
_wp12_gui/
  evidence.md                       # 本文件
  changes.diff                      # 本次**新增**文件 vs /dev/null
  existing-file-diff.patch          # 既有文件 old→new（7 个）
  scripts/
    gui_dsh_accept.py               # HTTP 等价模拟 GUI「加载样例 → 创建草稿」+ 取证
    run_accept.ps1                  # 一键复核（先起好 18303）
    make_diff.py                    # 重新生成 changes.diff / existing-file-diff.patch
  backup/
    baseline/                       # 改动前的文件（web_server.py 为逐字重建的旧版）
    manifest.json                   # 每个既有文件的基线/当前行数 + new_files 清单
  raw/                              # 原始输出（见 §3）
```

## 2. 改了什么

| 文件 | 改动 | 备注 |
|---|---|---|
| `scripts/web_server.py` | 新增 `--engine dsh`（+ `--dsh-home/--dsh-profile/--dsh-timeout`）、`DSHGeneratorProxy`、`build_dsh_generator`、`scan_dsh_sessions`、`attach_dsh_sessions_api`、`_serve_dsh`（bind→造生成器→主线程阻塞） | `fixture`/`real` 分支逻辑不变；`build_app` 仍返回 3 元组 |
| `scenarios/e2e/run_e2e.py` | `serve_uvicorn` 增加**可选** `host/port/log_level`（默认 `127.0.0.1/0/"warning"`） | e2e 调用点不传，行为逐字段不变；dsh 模式要固定端口 18303 |
| `web/app.js` | `loadDshSessions()` / `dshSessionsFor()` / `dshEvidenceHtml()`；`renderHead()` 在匹配到 `business_task_id` 时加 `DSH 证据` 一行；`loadTask()` 并行拉证据 | 空列表不渲染 → fixture 页面无 DSH 字样 |
| `web/style.css` | `.dsh-evidence` / `.dsh-fail` | 最小样式 |
| `web/README.md` | 启动项补一条 `--engine dsh` + 指到 `docs/gui-dsh.md` | 文档一致性 |
| `web/index.html` `web/task.html` `web/timeline.html` | 静态资源加 `?v=wp12b` | 否则改 JS 后浏览器用旧缓存（验收时踩到：页面空白） |
| `tests/test_web_dsh.py` | 新增 11 条离线用例 | 不联网、不起 DSH、不占端口 |
| `docs/gui-dsh.md` | 使用/契约/验收/失败口径/遗留 | — |

**没改**：评分器、评测集、`scenarios/e2e/run_e2e.py` 的 `dsh/real/mock` 三条断言路径、
`api/openapi.json`、`_wp2_e193/demo-run`、`runs/e2e/*` 历史产物。

## 3. 原始输出

| 文件 | 命令 | 结果 |
|---|---|---|
| `raw/pytest-baseline-before.txt` | `python -m pytest -q -p no:cacheprovider`（动手前） | **914 passed**，134.80 s |
| `raw/pytest-full.txt` | 同上（最终，`cmd /c … > 文件 2>&1`） | **925 passed / 0 failed**，135.48 s，**exit=0** |
| `raw/web-18303.stdout.log` / `stderr.log` | 18303 服务启动日志（dsh 模式） | URL/run_root/profile/timeout/证据路径 + uvicorn 访问日志 |
| `raw/gui-step1-sample-S2.json` | `GET /v1/scenarios/samples/S2` | 200 |
| `raw/gui-step2-create.json` | `POST /v1/scenarios/tasks`（`assemble=false`，带 `Idempotency-Key`） | **201**，**16.64 s** |
| `raw/gui-step3-task.json` | `GET /v1/scenarios/tasks/task-0001` | 200（`head.content` 216 字、`head.output.draft_md` 存在） |
| `raw/gui-step4-dsh-sessions.json` | `GET /v1/scenarios/dsh-sessions` | 200，`total=1`，`business_task_id=task-0001` |
| `raw/gui-accept.stdout.txt` | `python _wp12_gui/scripts/gui_dsh_accept.py` | 全程 stdout（含 `RESULT {...}`） |
| `raw/gui-meta.json` | `GET /v1/scenarios/meta` | `engine.kind=dsh`、`mock=false`、`ready=true`、`dsh_version=0.2.2-rc.5` |
| `raw/gui-index.html` / `gui-task.html` / `gui-tasks-list.json` / `gui-task-detail.json` | 静态页与接口原文 | 页面在 **dsh** 模式下没有"夹具演示"横幅 |
| `raw/gui-task-detail.png` | 浏览器（Edge agent tab）截图 | 详情页 `DSH 证据` 行：`由 DSH 会话 session-efe39c84… 生成 · 16.4s · 4 次工具调用 · profile=biz` |
| `raw/served-app.js` | `GET /app.js` | 服务端实际下发的 JS（`node --check` 通过） |

DSH 会话证据（**运行产物，不复制进本目录**，避免双份）：
`验收/tmp/gui-dsh-run/dsh/S2-initial-01/{prompt.txt,events.jsonl,stderr.log,meta.json,session.v4.jsonl}`
与 `验收/tmp/gui-dsh-run/{exec-audit.ndjson,approval-audit.ndjson,mcp-links.ndjson,trajectory.jsonl,review_audit.jsonl,artifacts/task-0001/r0001/draft.md}`。

## 4. 关键事实（逐条可复核）

1. **一次 GUI 创建 = 一次真实 DSH 会话**：`POST /v1/scenarios/tasks` 16.64 s，`meta.json`
   的 `elapsed_s=16.375`、`exit_code=0`、`launch_error=null`、`session_id=session-efe39c84-…`。
2. **模型自己调业务工具落稿**（不是服务端写文件）：
   `events.jsonl` = 23 行（`session`1 / `status`12 / `tool_call`4 / `tool_result`4 / `text`1 / `final`1）；
   `exec-audit.ndjson` 5 行 = `plugin-mounted` + 4 次 `allow`
   （`biz_read_context` → `biz_draft_write` → `biz_draft_validate` → `biz_draft_submit`），
   每条都带 `session_id` / `policy_fingerprint` / `subject{clerk-01,t1,public}`。
3. **任务由模型自己提交**：状态直接进 `pending_review`（`review_audit.jsonl` 有 `submit`），
   服务端没有再落第二版稿（`trajectory.jsonl` 4 行 = 4 次业务写调用）。
4. **页面证据**：详情页 `DSH 证据` 行与 `dsh-sessions` 同源（`business_task_id` 精确匹配）；
   `fixture` 模式该端点返回空列表，页面不出现 DSH 字样（`tests/test_web_dsh.py` 断言）。
5. **失败不静默**：`launch_error`/`timed_out`/`exit_code` 原样透出到端点与页面红字；
   DSH 未就绪时创建请求返回 **502**（`upstream_unavailable`），不会回退 fixture。

## 5. 基线说明（重要）

工作区**没有 git**，`scripts/web_server.py` 被整体重写：

- `backup/baseline/scripts/web_server.py` 是**逐字重建的改动前版本**（据改动前的
  `Read` 结果重建；行数 228 ↔ 当前 559）。若与读者手里的旧版有个别空白行差异，
  以 `b/` 侧（当前文件）为准，语义差异以 `existing-file-diff.patch` 为准。
- 其余 6 个既有文件的基线是"当前文件**反向应用本次替换**"机械得到（`scripts/make_diff.py`
  里的 `REVERSERS`，可复跑核对）。

复跑：`python _wp12_gui/scripts/make_diff.py`。
