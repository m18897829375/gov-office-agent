# DSH × GPU 现场验收记录（2026-12-01）

> **边界先说清**：本文件只证明「e2e 验收时可以由 DSH 驱动业务 MCP 走完闭环」。
> **DSH 不是本产品的运行时依赖**：产品默认用 fixture/real 生成器，`deploy/README.md` 明确
> 不含 DSH 本体；DSH 目前是可选的验收运行时（`run_e2e.py --engine dsh`）。若要把它变成
> 产品运行时，见文末「要变成产品运行时还差什么」。

> 目的：在真实 GPU 引擎上，用项目自带的 DSH 集成跑三场景闭环，验证「DSH 真在项目里干活」而不是 mock。
> 结论先说：**3 次真实运行；前 2 次稳定失败（暴露 1 个真缺陷），修复后第 3 次 5/5 通过。**

## 1. 环境

| 项 | 值 |
|---|---|
| GPU 实例 | `ssh -p 19130 root@connect.westd.seetacloud.com`（AutoDL，RTX 3090 48G） |
| 引擎 | vLLM 0.31.0，`moe-a3b`，`--max-num-seqs 16` / `mnbt 8192` / `priority`，pid 6618 |
| 健康 | `6017/health` 200；`num_requests_running=0`（运行前） |
| 本地隧道 | ssh 本地 6017 → 远端 6017（pid 5068） |
| DSH | 安装版 `0.2.2-rc.5`，profile `biz`，home `harness-v1/dsh/dsh-home` |
| 项目代码 | `harness-v1`（本次含 2026-12-01 的 S2 修订提示词修复） |

## 2. 三轮结果（同一命令、同一 profile、真实模型）

| run | 结果 | 断言 | 关键现象 |
|---|---|---|---|
| `gpu-accept-01` | **fail** | 1/5 红 | S2 修订轮：`draft.write(200)` → `revision.revise(500)` → `submit`；r2 `source=generated` |
| `gpu-accept-02` | **fail** | 1/5 红 | **同上，复现**（不是偶发） |
| `gpu-accept-03` | **pass** | 5/5 绿 | 修复后 S2 修订轮：`revision.revise(200)` → `submit`；r2 `source=revised` |

证据目录：`harness-v1/runs/e2e/gpu-accept-20261201/gpu-accept-0{1,2,3}/`。

## 3. 失败根因链（可复核）

1. 断言 1（D3 口径）要求三场景都出现 `source=revised` 的 revision；
2. S2 修订会话里模型**先调 `biz_draft_write`**（新建初稿，产生 r2 `source=generated`），随后再调 `biz_revision_revise`；
3. 该 revise 落到 `POST /v1/scenarios/tasks/task-0001/drafts` 返回 **500**（状态已冲突，但错误映射不当，应为 409）；
4. 随后 `submit` r2，任务走完 `approve → final`，但 r2 的 `source` 不是 `revised` → 断言 1 失败。

复核命令：

```powershell
$d = "harness-v1\runs\e2e\gpu-accept-20261201\gpu-accept-01"
# ① 会话级工具序列（看 S2-revise 先写后改）
Get-Content "$d\mcp-links.ndjson" | ForEach-Object { $_ | ConvertFrom-Json } |
  Group-Object dsh_session_id |
  ForEach-Object { "$($_.Name): " + (($_.Group | Sort-Object ts | ForEach-Object { "$($_.tool)($($_.http_status))" }) -join ' -> ') }
# ② 版本来源（应为 generated(1), revised(2)；失败时是 generated(1), generated(2)）
python -c "import sqlite3;c=sqlite3.connect(r'$d\runtime\review.db');print(list(c.execute('select task_id,revision,source from revisions where task_id=''task-0001'' order by revision')))"
```

## 4. 修复与复验

- 修复点：`scenarios/dsh_generator.py` 的 `_REVISE_STEPS` 增加**硬约束**——修订轮禁止调用 `biz_draft_write`，只允许 `biz_revision_revise` + `biz_draft_submit`；遇状态冲突先重读 status 再重试 revise，不得改用新建初稿。
- 影响面测试：`tests/test_dsh_generator.py`、`tests/test_scenario_pipeline.py` **28 passed**。
- 复验：`gpu-accept-03` 5/5 通过，S2 r2 `source=revised`。

## 5. 你可以自己看什么（DSH 在项目里的真实落点）

| 看什么 | 路径 | 说明了什么 |
|---|---|---|
| 每场景一次 DSH headless 会话 | `scenarios/e2e/gpu-accept-00X/dsh/<label>/` | 7 个会话（S1/S2/S3 × initial/revise + S2-restore） |
| 模型事件流 | `dsh/<label>/events.jsonl` | 模型 `tool_call` / `tool_result` / `text` / `final` |
| 会话元数据 | `dsh/<label>/meta.json` | `profile=biz`、`dsh_exe`、`write_tools`、token 用量、耗时 |
| 提示词 | `dsh/<label>/prompt.txt` | 本轮给模型的完整指令（含工具约束） |
| 工具→HTTP 映射 | `mcp-links.ndjson` | 证明调用链：**DSH 会话 → MCP 工具 → HTTP API → 网关** |
| 自研审计双链 | `audit.ndjson`、`review_audit.ndjson` | 每步决策/版本/提交/审批哈希链 |
| 插件审计 | `exec-audit.ndjson`、`approval-audit.ndjson` | L1/L2 插件决策（a2 修复后才有） |
| 人类可读产物 | `final/`、`artifacts/task-*/r*/final.md` | 公文/问答/纪要正文，不是 JSON |
| 版本来源 | `runtime/review.db` 的 `revisions.source` | `generated` / `revised` / `restored` |

**代码入口**（想读实现就看这四处）：
- `scenarios/dsh_generator.py`：prompt 构造、DSH 会话、工具调用约束、事件解析；
- `dsh/run_task.py`：如何启动 DSH（`DSH_HOME`、`DSH_EXE`、`ELECTRON_RUN_AS_NODE=1`）；
- `dsh/setup_home.py`：profile 生成（`cordis.patch.yml`、MCP 注入）；
- `plugins/gov-pre-execute`、`plugins/gov-approval`：L1 策略与 L2 审批插件。

## 6. 复跑命令（现场验收用）

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1
$env:PYTHONPATH='src'
python scenarios\e2e\run_e2e.py --engine dsh --scenario all `
  --out runs\e2e\gpu-accept-20261201 --run-id gpu-accept-04 `
  --base-url http://127.0.0.1:6017 --model moe-a3b `
  --dsh-home "C:\Users\ASUS\Desktop\agent开发项目\harness-v1\dsh\dsh-home" `
  --dsh-profile biz --dsh-timeout 300
```

期望：`exit 0`、`result=pass`、5/5 断言、`mock=false`、约 140–180 秒。

### 6.5 单场景现场演示（只跑一次 DSH 会话，约 15 秒）

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1
python ..\验收\demo_dsh_gpu.py
```

它会按顺序打印：GPU 提交前计数 → `POST /v1/scenarios/tasks`（201，触发一次真实 DSH 会话）→ 提示词前 700 字 → 模型事件流（`read_context → draft_write → draft_validate → draft_submit → DONE`，含 `_dsh` 会话/调用号）→ MCP→HTTP 映射（200 + exact join）→ 落盘 `draft.md` 正文 → 审计链类型计数 → GPU 提交后计数（token/请求增量）。证据落 `验收/tmp/demo-<时间戳>/`。

2026-12-01 实测：会话 13.4 s、23 事件；GPU 增量 **prompt_tokens +30,250、generation_tokens +513、成功请求 +5**；`runtime/audit.jsonl` 4 行（`decision.made`×2、`tool.executed`×2）。

## 7. 残余问题（如实登记）

1. **API 错误映射**：状态冲突的 `POST /drafts` 仍返回 500（应 409）。修复前靠提示词规避，未改错误码——建议下一轮修（不影响本次断言）。
2. **断言 1 对模型工具选择敏感**：即便提示词已硬约束，若模型再次违规，断言仍会红。建议把「修订轮禁用 draft_write」做成**工具面限制**（MCP 侧不暴露该工具），而不是只靠提示词。
3. **窗口非独占**：本次引擎无其他流量（`num_requests_running=0`），但未做锚点等价判定；结论只对「DSH 闭环可用」成立，不用于性能结论。
4. **GPU 证据**：验收期间 vLLM 累计 `prompt_tokens_total≈1.08e6`、`generation_tokens_total≈4.7e4`、`request_success_total(stop)=344`（含当日其他运行）；单轮 DSH 会话约 19–25 s/场景。

## 8. 对既有报告口径的修正

此前报告 §11.1/§12 写的「A2 e2e 5/5」只代表 2026-11-30 22:04 那一轮**抽中**了正确工具选择；2026-12-01 的 GPU 现场验收 2/2 复现失败后修复，才真正稳定通过。**对外应改为：DSH 闭环 5/5 的成立依赖 2026-12-01 的修订轮提示词修复，修复前后证据均在案。**
