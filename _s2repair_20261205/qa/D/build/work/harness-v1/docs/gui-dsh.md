# GUI 直接触发真实 DSH 会话（WP12）

> 目标：在审批台 UI 点一次「新建任务」，就真的拉起一次 **DSH headless 会话**（本地 vLLM
> `moe-a3b` 模型 + `mcp/business_server.py` 的 6 个业务工具），并在**任务详情里显示这次
> DSH 会话的证据**——用 GUI 就能证明 DSH 真的接入了业务，而不是夹具/直连模型冒充。
>
> 本文只描述**新增**的 `--engine dsh`、`/v1/scenarios/dsh-sessions` 与任务详情那一行证据。
> `--engine fixture` / `--engine real` 的行为逐字段不变；`scenarios/e2e/run_e2e.py` 的
> `dsh/real/mock` 三条路径与断言也不变（唯一改动是 `serve_uvicorn` 多了**可选**的
> `host/port/log_level`，默认值与旧行为完全一致）。

---

## 1. 一条命令起一个「能真跑 DSH」的审批台

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1

$env:GOV_SCENARIO_RUN_ROOT = "C:\Users\ASUS\Desktop\agent开发项目\harness-v1\验收\tmp\gui-dsh-run"
$env:GOV_API_KEYS = '{"clerk-key":{"user_id":"clerk-01","tenant_id":"t1","roles":["clerk"],"clearance":"public"},"reviewer-key":{"user_id":"reviewer-01","tenant_id":"t1","roles":["reviewer"],"clearance":"internal"},"admin-key":{"user_id":"admin-01","tenant_id":"t1","roles":["admin"],"clearance":"sensitive"}}'

python scripts/web_server.py --port 18303 --engine dsh `
  --dsh-home "C:\Users\ASUS\Desktop\agent开发项目\harness-v1\dsh\dsh-home" `
  --dsh-profile biz --dsh-timeout 300
```

启动后浏览器打开 **`http://127.0.0.1:18303/#key=clerk-key`**（`#key=` 是本地演示用的
身份快捷方式，只写 `localStorage`，不是生产登录方案）。

前置条件（缺一个就**拒绝启动**，不静默降级）：

| 条件 | 检查点 | 失败表现 |
|---|---|---|
| 本机模型服务 | `http://127.0.0.1:6017/health` == 200 | `--engine dsh but 6017 /health is not 200`（exit 2） |
| DSH profile | `<dsh-home>/profiles/<profile>/cordis.patch.yml` | `DSH profile missing: …`（exit 2） |
| 端口 | 18303 未被占用 | `[web] 启动失败（127.0.0.1:18303）`（exit 2） |

### 与 `run_e2e.py` 的同构关系

`web_server.py --engine dsh` 复用了 e2e 的 **holder + factory** 模式：

```python
# build_app(engine_kind="dsh")：只装工厂，不构造生成器（所以不启动 DSH）
holder: dict = {}
ScenarioOptions(generator_factory=lambda _rt: DSHGeneratorProxy(holder))

# _serve_dsh()：先 bind 真实 socket，再用这个 base_url 造生成器
with serve_uvicorn(app, host=args.host, port=args.port) as base_url:
    generator, client = build_dsh_generator(base_url=base_url, run_root=run_root, ...)
    holder["generator"] = generator
    holder["ready_event"].set()
```

- **必须先 bind**：MCP 业务服务器是**独立进程**，它通过 `DSH_BIZ_API_BASE` 回调本服务；
  只有真端口能通（`TestClient`/ASGI 内循环不行）。
- 生成器用 `run_dir=<run_root>`，于是 `dsh/run_task.run()` 把证据写到
  `<run_root>/dsh/<label>/`（`prompt.txt` / `events.jsonl` / `stderr.log` / `meta.json` /
  `session.v4.jsonl`），正好是 `dsh-sessions` 扫的位置。
- `DSHGeneratorProxy`：`ScenarioApp` 会缓存第一次装配出来的生成器，所以缓存的是**代理**；
  真生成器就绪前，生成请求显式 502（不会悄悄回退 fixture），就绪后透传。
- 常驻形态：后台线程 uvicorn + 主线程阻塞等待，**Ctrl+C 退出**；退出前关掉 httpx client 与 runtime。

---

## 2. 只读端点 `GET /v1/scenarios/dsh-sessions`

```
GET /v1/scenarios/dsh-sessions
Authorization: Bearer <key>          # 与 /v1/scenarios/tasks 同一套认证（clerk/reviewer/admin 都可读）
```

响应（`{"items": [...], "total": n}`，按 `started_at` 倒序，最新在前）：

```json
{
  "items": [
    {
      "label": "S2-initial-01",
      "session_id": "session-efe39c84-12ff-43aa-b867-e80f26cdfb51",
      "business_task_id": "task-0001",
      "stage": "initial",
      "elapsed_s": 16.375,
      "tool_calls": 4,
      "write_tools": ["mcp__business__biz_draft_write",
                      "mcp__business__biz_revision_revise",
                      "mcp__business__biz_draft_submit"],
      "events": 23,
      "started_at": "2026-12-01T18:09:32+08:00",
      "profile": "biz",
      "exit_code": 0,
      "timed_out": false,
      "launch_error": null,
      "stderr_path": "…\\验收\\tmp\\gui-dsh-run\\dsh\\S2-initial-01\\stderr.log"
    }
  ],
  "total": 1
}
```

契约要点：

- **找不到会话不报错**：`<run_root>/dsh` 不存在、目录空、或所有 `meta.json` 都坏掉 →
  `{"items": [], "total": 0}`，**不 500**；坏的单个 `meta.json` 跳过，其余照常返回。
- 额外字段 `exit_code / timed_out / launch_error / stderr_path` 是**失败可见**用的
  （UI 会红字标出"DSH 会话失败"，报告里贴 `stderr.log`）。
- 不返回 `_dsh` 令牌、不返回 `env_keys` 的值、不返回任何 API key：只挑展示用字段。
- `include_in_schema=False`：**不写进 `api/openapi.json`**，既有的 path 计数契约
  （`tests/test_web_contract.py::test_ui_endpoints_exist_in_openapi`）不受影响。

---

## 3. 任务详情里的那一行证据

`web/app.js` 在 `loadTask()` 里并行拉一次 `dsh-sessions`（失败只记错误、不阻塞详情页），
`renderHead()` 里按 `business_task_id == 任务 id` 匹配：

```
DSH 证据   由 DSH 会话 session-efe39c84… 生成 · 16.4s · 4 次工具调用 · profile=biz
```

- 只匹配到会话才渲染这一行；`fixture` / `real` 模式下端点返回空列表 →
  **页面上不会出现任何 DSH 字样**（有测试断言）。
- `session_id` 形如 `session-<uuid>`，取 uuid 段前 8 位（`session-efe39c84…`）——
  若机械取「前 8 位」会永远是 `session-…`，不可读。
- 同一任务多次生成（`revise`）会有多条会话：显示**最新一条**，并附 `（另有 N 个会话）`。
- 会话失败（`launch_error` / `timed_out` / `exit_code≠0`）时追加红字
  `DSH 会话失败：<原因>`，**不静默**当成"没生成"。
- 静态资源引用加了 `?v=wp12b`（`index.html` / `task.html` / `timeline.html`）：
  改 JS/CSS 后浏览器不会拿旧缓存（验收时就踩到这个坑：旧 `app.js` 被缓存 → 页面空白）。

---

## 4. 验收步骤（手点 + HTTP 等价）

### 4.1 手点（GUI）

1. 浏览器开 `http://127.0.0.1:18303/#key=clerk-key`（右上角身份 = **起草人 clerk-01**）。
2. 场景选 **S2 公文初稿**，点 **加载合成样例**。
3. 勾选 **「仅模型原文（不装配；演示审核拦截）」**（= `assemble=false`，与验收口径一致）。
4. 点 **创建草稿** —— 这一步会**真的跑一次 DSH 会话**，浏览器转圈约 **14–25 s**
   （本机实测 **16.6 s**），成功后自动跳到任务详情 `task.html?id=task-0001`。
5. 详情页头部应出现 **`DSH 证据`** 一行（见 §3）；状态 `待审核`（**DSH 会话里模型自己
   `biz_draft_submit`**，所以直接进 `pending_review`）。
6. 复核证据：`GET /v1/scenarios/dsh-sessions` 里该 `business_task_id` 的 `session_id`
   与页面上的短 ID 一致；打开 `<run_root>/dsh/<label>/meta.json` 看 `elapsed_s` / `tool_calls`。
7. （可选）切到 **审核人 reviewer-01** → 待审队列 → 驳回/批准 → 切回起草人 **定稿**。

### 4.2 HTTP 等价（GUI 的 create 就是这一个请求）

```powershell
$H = @{ Authorization = "Bearer clerk-key" }
$sample = Invoke-RestMethod -Uri http://127.0.0.1:18303/v1/scenarios/samples/S2 -Headers $H
$body = @{ scenario = "S2"; input = $sample.input; submit = $false; assemble = $false } | ConvertTo-Json -Depth 8
$created = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:18303/v1/scenarios/tasks `
  -Headers ($H + @{ "Idempotency-Key" = "gui-accept-1" }) -ContentType "application/json" -Body $body
$created.task_id
Invoke-RestMethod http://127.0.0.1:18303/v1/scenarios/dsh-sessions -Headers $H | ConvertTo-Json -Depth 6
```

一键脚本（本仓库自带，含计时与落盘）：`python _wp12_gui/scripts/gui_dsh_accept.py http://127.0.0.1:18303`。

### 4.3 本次真实验收结果（2026-12-01 18:09，本机 GPU 6017 已起）

| 项 | 结果 |
|---|---|
| `POST /v1/scenarios/tasks` | **201**，**16.64 s**（DSH 会话本体 `elapsed_s=16.375`） |
| `task_id` / 状态 | `task-0001` / `pending_review`（模型自己 submit） |
| `head.content` | 216 字（markdown 公文正文，见 `artifacts/task-0001/r0001/draft.md`） |
| `head.output.draft_md` | 存在（216 字，与 content 同源；另有 `format_check`/`elements_table`） |
| `validation.ok` | `false` —— **预期**：`assemble=false` 的"仅模型原文" |
| `dsh-sessions` | `total=1`，`business_task_id=task-0001`，`session-efe39c84…`，`tool_calls=4`，`events=23`，`profile=biz` |
| 工具链 | `exec-audit.ndjson` 5 行（1× plugin-mounted + 4× allow：read_context / draft_write / draft_validate / draft_submit） |
| 其它证据 | `approval-audit.ndjson` 1 行、`mcp-links.ndjson` 2 行、`trajectory.jsonl` 4 行、`review_audit.jsonl` 2 行 |
| GUI 渲染 | 详情页 `DSH 证据` 行：`由 DSH 会话 session-efe39c84… 生成 · 16.4s · 4 次工具调用 · profile=biz` |

截图：`_wp12_gui/raw/gui-task-detail.png`；HTTP 原始响应：`_wp12_gui/raw/gui-step{1..4}-*.json`。

---

## 5. 失败口径（不静态回退）

| 失败点 | 表现 | 证据位置 |
|---|---|---|
| 6017 不可达（启动时） | 拒绝启动，exit 2 | 终端 stderr |
| profile 缺失 | 拒绝启动，exit 2 | 终端 stderr |
| 生成器尚未就绪（bind 后 1–2 s 窗口内点创建） | 请求最多等 `ready_wait_s`（120 s）；仍未就绪 → **502** `upstream_unavailable` / `generation_failed` | 响应体 `error.message` |
| DSH 子进程非 0 / 超时 | **502** `upstream_unavailable`（`GenerationError` 文案带 `evidence:` 路径与 stderr 尾） | `dsh/<label>/meta.json` 的 `launch_error`/`exit_code`、`stderr.log` |
| DSH 事件里没有业务写结果 | **502**（"events contain no … tool_result with task_id"） | `dsh/<label>/events.jsonl` |

`fixture` 生成器**不会**被当成 dsh 的兜底：`--engine dsh` 下 `meta.engine.mock=false`、
`kind=dsh`，页面不显示"夹具演示"横幅。

---

## 6. 测试（离线，不联网、不启 DSH）

```powershell
python -m pytest tests/test_web_dsh.py -q        # 11 passed
python -m pytest -q                              # 全量（基线 914 + 新增 11 = 925）
```

`tests/test_web_dsh.py` 覆盖：

1. `build_app(engine_kind="dsh")` 返回 app、**不构造** `DSHGenerator`、不产生 `dsh/` 目录；
2. 生成器未就绪时创建任务 → **502**（不静默回退）；
3. `DSHGeneratorProxy`：未就绪 `describe(ready=false)` + 生成报错；就绪后透传；
4. `dsh-sessions` 字段正确（伪造 `meta.json`，形状同真实 meta）；
5. 空目录 / 无 `dsh/` / 坏 JSON / 非对象 JSON → 空列表或跳过，**不 500**；
6. 最新会话在前的排序 + 失败字段（`exit_code/launch_error/timed_out`）；
7. 认证口径与 `/v1/scenarios/tasks` 一致（无 Bearer → 401，三种 key 均可读）；
8. 端点不进 openapi；fixture 模式 `engine.mock=true` 且证据为空；
9. 页面契约（`app.js` 含端点与那行模板、只在有匹配时渲染、失败红字；`style.css` 有对应类）。

---

## 7. 已知局限 / 遗留

1. **并发**：`DSHGenerator` 的 `_seq` 是进程内自增，两个并发"新建任务"可能拿到同一个
   `<scenario>-<stage>` label（证据目录互相覆盖，会话本身都在）。GUI 单人点按场景不会触发；
   要支持并发需给 label 加唯一后缀（属 `scenarios/dsh_generator.py` 的改动，本次不动）。
2. **重启后 label 复位**：同一 `run_root` 重启服务，`S2-initial-01` 目录会被新会话覆盖
   （`business_task_id` 不同）。需要"历史会话全留"时请每次换 `GOV_SCENARIO_RUN_ROOT`。
3. **运行时长**：一次真实会话 14–25 s，GUI 的 `fetch` 没有超时设置（浏览器默认较宽），
   但反向代理若设 30 s 超时会截断 —— 本地直连无此问题。
4. **权限**：`dsh-sessions` 是**所有已认证主体可读**（与 `/v1/scenarios/tasks` 同口径），
   未按租户/任务可见性过滤（会话 meta 里没有 tenant 字段）；多租户上线前需要补。
5. **抓的是本机 DSH 安装**：`dsh_home` / `dsh_exe` / `dsh_cli` 与 e2e 同源（默认取
   `dsh/run_task.py` 的常量）；换机需 `python dsh/setup_home.py` 重建 home。
