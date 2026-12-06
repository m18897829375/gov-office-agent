# 待审任务 · 审批台就绪信息（E193 / WP2）

> 状态：**服务已在后台运行，3 条待审全部处于 `pending_review`，未做任何裁决。**
> 复核完请自行在页面上点「批准/驳回」。

## 1. 审批台地址与一键登录

| 项 | 值 |
|---|---|
| 服务地址 | `http://127.0.0.1:18301` |
| 生成器 | `fixture`（mock=true，不依赖 6017 引擎） |
| **一键登录链接（审核人）** | **http://127.0.0.1:18301/#key=reviewer-key** |
| 一键登录链接（起草人） | `http://127.0.0.1:18301/#key=clerk-key` |
| 当前身份键名 | 审核人 **`reviewer-key`**（claim `user_id=reviewer-01`, roles `["reviewer"]`）；起草人 **`clerk-key`**（`clerk-01`, roles `["clerk"]`） |
| 身份隔离 | 提交人 `clerk-01` ≠ 审核人 `reviewer-01`；clerk 点裁决一律 **403**，自审不成立 |

`#key=` 打开即写入 `localStorage.gov_key` 并按该身份工作（等价于切"当前身份"下拉框）。
**该链接仅本地演示用，生产禁用**（URL 会进历史记录/代理日志/截图；生产走 SSO）。

## 2. 三条待审任务

| # | 场景 | 任务号 | 审批单号 | 版本 | 期望动作 |
|---|---|---|---|---|---|
| 1 | S2 公文初稿（首稿） | **`task-0001`** | `review-0001` | r1 | **驳回**（建议 `reason_code=格式不合规` 或 `要素缺失`） |
| 2 | S2 公文初稿（第 2 版） | **`task-0002`** | `review-0002` | r2 | **批准** |
| 3 | S1 政策法规问答 | **`task-0003`** | `review-0003` | r1 | **批准**（引用门禁会在批准前重算） |

- 提交人：`clerk-01`（`clerk-key`）· 审核人：`reviewer-01`（`reviewer-key`）
- S2 第 2 版是 `draft → revise`（`source=revised`，`parent_revision=1`），**没有先驳回 r1**，
  因此这 3 条链路里不存在任何已决审批单。
- 页面路径：首页「待审队列」→ 点任务号进详情 → 底部「批准 / 驳回」按钮
  （按钮可见性来自 `GET /v1/scenarios/tasks/{id}` 的 `allowed_actions=["approve","reject","timeout"]`）。

## 3. 复核命令（只读，不改状态）

```powershell
# 待审队列（3 条）
curl.exe -s -H "Authorization: Bearer reviewer-key" "http://127.0.0.1:18301/v1/scenarios/reviews?status=pending_review"

# 单条详情（看 allowed_actions 与正文）
curl.exe -s -H "Authorization: Bearer reviewer-key" "http://127.0.0.1:18301/v1/scenarios/tasks/task-0001"

# 本目录下的自动取证
python _wp2_e193/verify_console.py --base http://127.0.0.1:18301
```

## 4. 服务生命周期

- 后台 job：`pwsh-bfff589378224d73`（`python scripts/web_server.py --port 18301 --engine fixture`）
- 运行目录：`_wp2_e193/demo-run/`（`review.db` / `artifacts/` / `review_audit.jsonl` / `trajectory.jsonl`）
- 日志：`_wp2_e193/console.out.log`（stdout）/ `_wp2_e193/console.err.log`（stderr）
- 停止：结束该 job / 关掉占用 18301 的 python 进程；**不要**占用 51514 与 51992。

## 5. 网关审批（挂起）通道

首页新增「网关审批（挂起）」面板（reviewer/admin 可见）：

- 列表：`GET /v1/approvals/deferred?status=pending`
- 裁决：`POST /v1/approvals/deferred/{id}/decide`（body `{"decision":"approve"|"reject"}`）
- 批准后**不代执行**：由 DSH 侧 `allowed-once` 回填后执行。
- 自审（requester == approver）→ 403；重复裁决 → 409。

> 2026-11-30 18:43 已用**去 eval-v1 依赖**的新代码重启过一次；`demo-run/` 未清空，3 条任务号与审批单号不变（重启后已复验：队列 3 条、clerk 裁决 403）。
