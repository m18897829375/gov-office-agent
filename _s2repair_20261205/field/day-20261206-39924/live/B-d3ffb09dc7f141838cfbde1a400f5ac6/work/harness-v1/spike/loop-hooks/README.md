# T5 spike：DSH Loop / Hooks 能力验证（一页复现）

结论见 [report.md](./report.md)。本文件只讲怎么重跑。

## 0. 前置
- 6017 隧道通：`curl http://127.0.0.1:6017/health` 返回 200；
- Pacer 耐久跑不受影响：读 `workspace/pacer/evidence/durability/durability.state.json`，确认 `engine_ok=true`；
- `num_requests_waiting=0`（`curl http://127.0.0.1:6017/metrics | grep num_requests_waiting`）。

## 1. 隔离结构
```
spike/loop-hooks/
├─ dsh-home/profiles/t5-spike/        # 独立 DSH profile（DSH_HOME 覆盖，不碰 ~/.dsh）
│  ├─ cordis.yml / cordis.patch.yml   # 只保留 pwsh + llm 路由
│  └─ node_modules/@gov/loop-probe/   # 探针插件（pre/execute/post/result 四事件 + deny/cancel/budget）
├─ probes/
│  ├─ run_probe.ps1                   # 单次 headless 运行器（--patch / -Mode / -Max / -TimeoutSec）
│  ├─ patch-*.yml                     # 挂载探针 / 关并行 / 重开 read / 试装 hooks 桥
│  ├─ task-*.txt                      # 固定任务文本
│  ├─ loop_probe/                     # 插件源码（同一份会被拷进 profile node_modules）
│  └─ scan_*.js                       # 取证脚本：装了什么包、base bundle 有哪些行、哪些工具并发安全
└─ evidence/                          # 每次运行的 events/stderr/meta + loop-probe.ndjson 汇总
```

## 2. 运行
```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1\spike\loop-hooks
powershell -NoProfile -ExecutionPolicy Bypass -File .\probes\run_probe.ps1 `
  -TaskFile .\probes\task-one-call.txt `
  -Out .\evidence\e2_allow\e2 `
  -Patch "$PWD\probes\patch-loop.yml" `
  -Mode allow -TimeoutSec 120
```
`-Mode`：`allow | deny | cancel | budget`；`-Max` 在 budget 模式下生效；`-Tool` 可只对某个工具生效。

## 3. 关键证据
| 文件 | 说明 |
|---|---|
| `evidence/e1_hooks_codex/e1-stderr.log` | `dsh-hooks-codex` 不可用（ERR_MODULE_NOT_FOUND），但进程继续 |
| `evidence/e1b_hooks_claude/e1b-stderr.log` | 同上（claude-code 桥） |
| `evidence/loop-probe.ndjson` | 全部运行的管线事件（含完整参数、callId、sessionId、决策） |
| `evidence/e3_deny/` | deny 后模型看到的错误与 turn 继续 |
| `evidence/e3b_cancel/` | cancel → `ABORTED_BEFORE_DISPATCH`，模型重试 3 次 |
| `evidence/e4_budget/` | 第 2 次调用被 `BUDGET_EXCEEDED` 拒绝 |
| `evidence/e5c_reads_cap10/` vs `e5d_reads_cap1/` | 并行交错 vs 串行屏障 |
| `evidence/e6_kill_midtool/` | 中途 kill：无 tool_result，session 末条 `tool/call` |

## 4. 恢复原状
本 spike 只写自己目录；删除 `harness-v1/spike/loop-hooks/` 即可完全回滚。