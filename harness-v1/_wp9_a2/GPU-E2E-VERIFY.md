# GPU e2e 验证记录（A2 ① 的正面证据）

时间：2026-11-30 22:02:18 → 22:04:43（`duration_s=144.34`）· 引擎 `--engine dsh`（`mock=false`）
· 模型 `dsh/moe-a3b` @ `127.0.0.1:6017` · `--dsh-timeout 300` · exit code **0**
· run：`runs/e2e/a2-dsh/a2-dsh-01/`（7 个 DSH 会话，`events_total=169`）

命令（与 lead 给的一致）：

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1; $env:PYTHONPATH='src'
python scenarios\e2e\run_e2e.py --engine dsh --scenario all --out runs/e2e/a2-dsh --run-id a2-dsh-01 `
  --base-url http://127.0.0.1:6017 --model moe-a3b `
  --dsh-home "C:\Users\ASUS\Desktop\agent开发项目\harness-v1\dsh\dsh-home" --dsh-profile biz --dsh-timeout 300
```

## 1. 审计文件都生成且非空（ENOENT 修复的正面证据）

| 文件 | 大小 | 行数 | 组成 |
|---|---|---|---|
| `runs/e2e/a2-dsh/a2-dsh-01/exec-audit.ndjson` | 32 537 B | **37** | 7 `plugin-mounted` + **30** 条工具决策（全 `allow`，deny/cancel=0） |
| `runs/e2e/a2-dsh/a2-dsh-01/approval-audit.ndjson` | 2 617 B | **7** | 7 条 `plugin-mounted`（0 条带 `resolution`） |

L1 决策覆盖 6 个工具（`mcp__business__biz_read_context` 3、`biz_draft_validate` 3、`biz_draft_submit` 3、
`biz_draft_write` 2、`biz_task_status` 2、`biz_revision_revise` 1 …按 30 行合计），
说明**派生的 DSH 策略（`mcp__business__*` 前缀映射）真的在生效**，不是默认 deny。

对比 E199（同一台机、同一个 home）：两个文件都不存在；区别只是 `run_dir` 从相对变成绝对。
→ 这就是 `dsh_generator.run_dir = Path(run_dir).resolve()` 的正面证据。

## 2. 5 条 D3 断言 / mock / exit

`summary.json`：`result=pass`、`mock=false`、`engine=dsh`

| # | 断言 | ok |
|---|---|---|
| 1 | `three_scenarios_full_review_cycle` | true |
| 2 | `final_only_after_approved_and_finalize_denied` | true |
| 3 | `one_write_one_tool_call_one_trajectory` | true |
| 4 | `dual_chains_ok_and_trace_linked` | true |
| 5 | `dsh_events_not_lost_vs_tool_calls` | true |

进程 exit code **0**（`pwsh` 后台作业 `[status: completed, exit code: 0]`）。

## 3. `check_obs --require-links`：FAIL → PASS

```powershell
python obs\ingest.py --run-dir runs/e2e/a2-dsh/a2-dsh-01 --db _wp9_a2\obs-a2.db --namespace e199
python scripts\check_obs.py --db _wp9_a2\obs-a2.db --assert --require-links `
  --chain-audit runs/e2e/a2-dsh/a2-dsh-01/runtime/audit.jsonl `
  --chain-review runs/e2e/a2-dsh/a2-dsh-01/runtime/review_audit.jsonl
```

`_wp9_a2/logs/check-obs-a2.txt`：

```
# spans=339 traces=5 links=20 metrics=0 events=0
# links by_join_kind={'exact': 14, 'not_dsh_origin': 6} by_join_method={'dsh_param+idempotency_key': 14, 'none': 6}
PASS  kind[approval]                      actual=7                   threshold=>= 1
PASS  kind[tool]                          actual=50                  threshold=>= 1
PASS  write_tool_exact_join_ratio         actual=1.0                 threshold=== 1.0        14/14
PASS  heuristic_join_ratio                actual=0.0                 threshold=<= 0.05
PASS  unmapped_dsh_call_id                actual=0                   threshold=== 0
PASS  verify_chain[control] / [review]    ok=True (first_broken_seq=None)
# 结论：PASS（FAIL 0 / SKIP 0）
```

E199 唯一 FAIL 的 `kind[approval]`：**0 → 7**。

> **口径声明（必须如实写）**：这 7 个 approval span 来自 `@gov/approval` 的 7 条 `plugin-mounted`，
> **不是真实审批决策 span**（`approval-audit.ndjson` 里 0 条带 `resolution`）。
> 原因：策略里 3 个业务写工具是 `allow`，`allow` 不经过审批 seam，因此本轮没有审批请求，
> L2 只留下"已挂载"证据。与 11-27 跑通的 `chk-dsh-01` 完全同形态（那批也只有 `plugin-mounted`）。
> 要产生真实审批决策 span，必须另有 `require_approval` 场景——本卡不做，也不许为绿灯改策略。

## 4. `check_readability.py`：S1 首行 `#`

`_wp9_a2/logs/readability-a2.txt`：**files=17 pass=16 fail=1**（WP8 同脚本同 run：12 pass / 5 fail）。

S1 全部 4 个产物 **首行 = `# 政策法规问答`**（`heading=True`）：

```
PASS  runtime\artifacts\task-0003\r0001\draft.md   [S1] first='# 政策法规问答' heading=True
PASS  runtime\artifacts\task-0003\r0002\draft.md   [S1] first='# 政策法规问答' heading=True
PASS  runtime\artifacts\task-0003\r0002\final.md   [S1] first='# 政策法规问答' heading=True
PASS  final\S1-task-0003-final.md                  [S1] first='# 政策法规问答' heading=True
```

唯一 FAIL 是 `runtime\artifacts\task-0001\r0001\draft.md`（S2 `assemble=false` 的初稿）——
**按设计只有正文**，WP8 同一文件也是 FAIL，脚本自己的 NOTE 也点了这一条。不是回归。
所以本项判定：**S1 目标达成**；脚本整体 `RESULT: FAIL` 只是那一条 by-design 项（脚本没有豁免它）。

## 5. GPU 已释放

跑完立刻查（无其它消费者）：

```
vllm:num_requests_running{engine="0",model_name="moe-a3b"} 0.0
vllm:num_requests_waiting{engine="0",model_name="moe-a3b"} 0.0
```

本卡没有常驻进程占用 6017；`acl-loop` 可以直接开始 10 条答案验证。
（唯一常驻的是生产隧道 ssh 36392 / Pacer 39332，与 GPU 无关。）
