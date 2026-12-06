# 磁盘与日志卫生（P1-03 ④）

- **结论：WARN**　模式 `dry-run`　FAIL 0 / WARN 3
- 时间：2026-11-30T23:13:11+08:00　阈值来源：capacity.yaml `C:/Users/ASUS/Desktop/agent开发项目/harness-v1/ops/capacity.yaml`
- 可回收：**1.4MB**（10 项）　本次真删：0 项

## 水位与阈值

| 结论 | 项 | 实际 | 期望 |
|---|---|---|---|
| WARN | disk[C:\] | 86.25%（free 63.8GB / total 464.3GB） | < 80.0% 告警 / < 90.0% 红线 |
| PASS | runs/ 总量 | 17.8MB（1024 文件） | <= 5.0 GB |
| WARN | runs/ 陈旧文件（≥0.0 天） | 1024 个 / 17.8MB | 0（有就列建议，不一定非得清） |
| PASS | 日志超阈值 | 0 个 / 共 506 个 5.5MB | 单文件 < 200 MB |
| WARN | 清理候选 | 10 项 / 1.4MB | 0（有候选也只是建议，默认不删） |

## 磁盘水位

| 卷 | 总 | 已用 | 可用 | 使用率 |
|---|---|---|---|---|
| `C:\` | 464.3GB | 400.5GB | 63.8GB | 86.25% |

## runs/ 体积 Top

| 路径 | 体积 | 陈旧天数 |
|---|---|---|
| `runs/e2e/a2-dsh/a2-dsh-01/runtime/state.db` | 152.0KB | 0.0 |
| `runs/e2e/chk-dsh-01/runtime/state.db` | 152.0KB | 3.4 |
| `runs/e2e/d3-dsh-001/runtime/state.db` | 152.0KB | 3.4 |
| `runs/e2e/d3-final-check/runtime/state.db` | 152.0KB | 3.4 |
| `runs/e2e/d3-verify-lead/runtime/state.db` | 152.0KB | 3.4 |
| `runs/e2e/e199-dsh/e199-dsh-01/runtime/state.db` | 152.0KB | 0.1 |
| `runs/web-v1/state.db` | 148.0KB | 0.0 |
| `runs/web-v1/review.db` | 136.0KB | 3.5 |
| `runs/e2e/c5-mock-001/runtime/state.db` | 128.0KB | 3.6 |
| `runs/e2e/c5-mock-002/runtime/state.db` | 128.0KB | 3.6 |

## 日志体积 Top（≥256 KB）

| 路径 | 体积 | 陈旧天数 |
|---|---|---|

## 清理建议（dry-run 只打印，不执行）

```powershell
# 逐条确认后再执行；本脚本默认 dry-run
# python ops/disk_hygiene.py --apply --allow-prefix <前缀> --yes
# 建议清理 [stale-run 152.0KB age=0.0d] runs/e2e/a2-dsh/a2-dsh-01/runtime/state.db
# 建议清理 [stale-run 152.0KB age=3.4d] runs/e2e/chk-dsh-01/runtime/state.db
# 建议清理 [stale-run 152.0KB age=3.4d] runs/e2e/d3-dsh-001/runtime/state.db
# 建议清理 [stale-run 152.0KB age=3.4d] runs/e2e/d3-final-check/runtime/state.db
# 建议清理 [stale-run 152.0KB age=3.4d] runs/e2e/d3-verify-lead/runtime/state.db
# 建议清理 [stale-run 152.0KB age=0.1d] runs/e2e/e199-dsh/e199-dsh-01/runtime/state.db
# 建议清理 [stale-run 148.0KB age=0.0d] runs/web-v1/state.db
# 建议清理 [stale-run 136.0KB age=3.5d] runs/web-v1/review.db
# 建议清理 [stale-run 128.0KB age=3.6d] runs/e2e/c5-mock-001/runtime/state.db
# 建议清理 [stale-run 128.0KB age=3.6d] runs/e2e/c5-mock-002/runtime/state.db
```

清理记录：`C:/Users/ASUS/Desktop/agent开发项目/harness-v1/_wp11_ops/hygiene/cleanup-log.jsonl`
