# web — 最小业务 UI（C4）

> 静态页 + `fetch` + `fetch` 流式 SSE；同源调用 C3 的 `/v1/scenarios/**`。
> **不提供任何“任意工具执行”入口**；不加载外网 CDN；不含真实政务数据。

## 1. 启动

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_web.ps1
# 打开 http://127.0.0.1:3082
```

- 端口 **3082**（避开 6017 / 3080 / 3081）；`run_web.ps1 -Port 3083` 可覆盖。
- 开发演示 key：`clerk-key` / `reviewer-key` / `admin-key`（页面右上角切换；仅本地，不是生产身份方案）。
- 运行数据在 `runs/web-v1/`：`state.db` / `review.db` / `artifacts/` / `audit.jsonl` / `review_audit.jsonl` / `trajectory.jsonl`。
- **默认生成器是 DSH**（`--engine dsh`，产品路径）：点【创建草稿】会真跑一次 DSH headless 会话
  （模型 + 6 个业务 MCP 工具，约 14–25 s），`meta.engine.mock=false`、`model=dsh/moe-a3b`；
  前置是 `6017 /health` 200 且 `dsh\dsh-home\profiles\biz` 存在，缺一个就**拒绝启动**（exit 2）。
  任务详情多一行 `DSH 证据`（`由 DSH 会话 <id>… 生成 · <s>s · <n> 次工具调用 · profile=biz`，
  数据源 `GET /v1/scenarios/dsh-sessions`）；另有 `GET /v1/scenarios/tasks/{id}/sessions`
  给出该任务的会话证据列表。见 [docs/gui-dsh.md](../docs/gui-dsh.md)。
- **夹具（仅演示/测试）**：`powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_web.ps1 -Engine fixture`
  → `FixtureGenerator`（`engine.mock=true`），页面顶部黄色提示；只用于 UI/契约演示，**不代表模型能力、不是产品证据**。
- **直连真引擎（dev-only 对照）**：`... -Engine real -DevReal`；需要 `6017 /health` 200，
  页面不再显示 mock 横幅、`meta.engine.mock=false`。**不是产品路径**（绕过 DSH、无会话级证据），
  不显式给 `-DevReal` 会被拒绝启动。
- 也可直接用 Python 入口：`python scripts\web_server.py --port 3082 --engine dsh --dsh-home dsh\dsh-home --dsh-profile biz --dsh-timeout 300`。

## 2. 三步验收（手点）

### 第 1 步：起草人提交

1. 右上角身份选 **起草人 clerk-01**。
2. 场景选 **S2 公文初稿**，点 **加载合成样例**。
3. 勾选 **“仅模型原文（不装配；演示审核拦截）”**。
4. 点 **创建并提交** → 跳到任务详情，状态应为 `待审核`（`pending_review`）。

### 第 2 步：审核人驳回

1. 右上角切到 **审核人 reviewer-01**（页面会重载）。
2. 首页“待审队列”出现该任务；点任务进入详情。
3. 点 **驳回**，原因码选 **`要素缺失`**，说明填“缺少标准联系方式块”，确认。
4. 状态应变为 `已驳回`（`rejected`）；“审批记录”里能看到 `reason_code / reason_text / reviewer_id / decided_at`。

### 第 3 步：起草人修订 → 审核人批准 → 起草人定稿

1. 切回 **起草人**，打开任务，点 **按驳回意见重新生成** → 新 `r2`（`draft`，`parent_revision=1`）。
2. 点 **提交审核**。
3. 切到 **审核人**，点 **批准** → `approved`。
4. 切回 **起草人**，点 **定稿** → `final`；`最终产物` 显示 `artifacts/.../r0002/final.md`。
5. 在“审计”页可看到 control 链 + review 链；`review_audit` 应含 `review.submitted`、`review.decided`、`revision.created`、`task.finalized`。

### 审计自查（命令行）

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1
Select-String -Path runs\web-v1\review_audit.jsonl -Pattern 'review.submitted|review.decided|revision.created|revision.restored|task.finalized'
Select-String -Path runs\web-v1\audit.jsonl -Pattern 'decision.made|tool.executed'
```

- `review.decided` 的字段应含 `reviewer_id / reviewer_role / reason_code / reason_text / decided_at`；
- `audit.jsonl` 里每次 `scenario.write_artifact` 应有 1 条 `tool.executed`；
- `review_audit.jsonl` 的哈希链可由 `review.ReviewAudit.verify_chain()` 复核（C2 测试已覆盖）。

## 3. 页面能力

| 页面 | 能力 |
|---|---|
| `index.html` | 身份切换；S1/S2/S3 创建表单；加载合成样例；创建草稿/创建并提交；任务列表；待审队列（reviewer/admin） |
| `task.html` | 任务头（状态/版本/截止/生成器/控制面状态）；提交/修订/回退/定稿/批准/驳回；正文（切版）；校验 JSON；S1 引用逐条 ✓/✗；统一 diff；轨迹；双审计链；SSE 实时事件 |
| `app.js` | 全部 `fetch` 带 `Authorization: Bearer`；SSE 用 `fetch` 流（`EventSource` 不能带自定义头）；所有动态文本经 `textContent`/`esc` |
| `style.css` | 本地样式，无外网字体/CDN |

**明确不做**：任意工具执行入口、`danger-full-access`、token 流式、文件上传、webhook、OA/SSO 登录、真实政务数据。

## 4. 契约测试（无浏览器）

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1
python -m pytest tests/test_web_contract.py -q
```

覆盖：静态文件存在/引用关系、UI 使用的端点都在 `api/openapi.json`、无 `tool-calls`/`danger-full-access`、`run_web.ps1` 端口 3082、README 三步、以及用 `TestClient` 走一遍 UI 调用的 mock 流程。

## 5. 已知边界

- 身份是**静态开发 key**（页面右上角）；后端已支持 OIDC（`GOV_AUTH_MODE=oidc`，见 `docs/p1-sso.md`），
  但 Web 的 `/sso/callback` 浏览器会话**尚未实现**，生产需前置 OIDC 网关或完成该改造。
- 默认生成器是 **DSH**（`--engine dsh`，产品路径）；`-Engine fixture` 才用夹具（`mock=true`，仅演示/测试）；
  `-Engine real -DevReal` 是 **dev-only** 直连对照（`moe-a3b`），不作为产品路径；e2e 证据在 `runs/e2e/<run>/`。
- 同一进程单 worker；SQLite（review 库 SQLAlchemy/WAL）；不是多 worker/Postgres 形态。
- `follow=1` SSE 为轮询跟随（服务端 0.5s 轮询 + idle 关闭），不是 token 级流式。
- 非创建人 clerk 查看他人任务返回 403（C3 口径）；如需防枚举改 404 需同步改测试。

## 6. DSH（默认）/ 夹具 / 真引擎对照

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1
# UI 默认：DSH 真实会话（需 6017 /health 200 + profile 存在）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_web.ps1
# UI 夹具（仅演示/测试；mock=true，不产生 DSH 会话）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_web.ps1 -Engine fixture
# UI 直连真引擎（dev-only 对照；必须显式 -DevReal）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\run_web.ps1 -Engine real -DevReal

# e2e 默认 DSH：S1/S2/S3 + 人审/回退 + 6 断言 + evidence
python scenarios/e2e/run_e2e.py --engine dsh --out runs/e2e --run-id b1-single-01
# 直连对照（dev-only；不显式 --dev-real 会 exit 2）
python scenarios/e2e/run_e2e.py --engine real --dev-real --out runs/e2e --run-id dev-real-01
# 无引擎（仅 CI / 断网；不会冒充真引擎）
python scenarios/e2e/run_e2e.py --engine mock --out runs/e2e --run-id ci-mock-01
```

e2e 产物：`summary.json` / `requests.jsonl` / `events.ndjson` / `audit.ndjson` / `trajectory.ndjson` / `final/*.md`。
`summary.engine` 为 `dsh` / `moe-a3b` / `mock`，`summary.mock` 明确区分；DSH 口径 6 条断言、C5 口径 5 条断言，
全为 `true` 才退出 0。


## 一键登录链接（E193，**仅本地演示，生产禁用**）

    http://127.0.0.1:<port>/#key=reviewer-key

打开即把 `key` 写入 `localStorage.gov_key`（等同切换"当前身份"下拉框），
用于把"审批人视角"直接发给复核者。

**生产禁用**：URL 片段会进浏览器历史、代理/网关访问日志、截图与工单；
生产环境必须走 SSO/OIDC（`GOV_AUTH_MODE=oidc` 已实现，配置见 `docs/p1-sso.md`；
Web 的浏览器会话改造仍需 OA 回调登记，见该文档 §10）。

## 网关审批（挂起）面板

首页新增"网关审批（挂起）"卡片：列出 DSH L2 `require_approval` 挂起单
（`GET /v1/approvals/deferred`），reviewer/admin 可直接批准/驳回
（`POST /v1/approvals/deferred/{id}/decide`）。审批台**不代执行**：批准后由
DSH 侧以 `allowed-once` 回填并自行执行，避免"从控制台重放工具调用"的越权路径。
