# M2-a：`tools/pre-execute` 策略闸门（T9 / backlog T-01 的 L1 层）

本目录是 **DSH 内进程策略层（L1）** 的落地与验收证据。依据：

- **T5**（`../../spike/loop-hooks/report.md`）：`tools/pre-execute` 在 headless 确实触发、可确定性 `deny`、**拿得到完整参数**；`deny` 后 `turn` 不终止；无原生预算。
- **T4**（`../../spike/approval-answerer/report.md`）：审批请求拿不到参数 → 参数级策略只能落本层或网关。
- **E136/E137**：契约已加 `exec_layer` 与 `protocol: native`。

## 组成

| 文件 | 作用 |
|---|---|
| `policy/e2e-policy.yaml` + `e2e-tools.yaml` | E2E 专用策略（原生 `read` 放行、`write` 走审批、默认拒绝）与工具属性 |
| `policy/e2e-policy.rules.json` | 由 `policy/compile_json.py` 编译（确定性，键排序 + 2 空格缩进） |
| `probes/patch-pre-execute.yml` | 把 `@gov/pre-execute` 挂到 profile 的 overlay |
| `probes/run_e2e.ps1` | 隔离 `DSH_HOME` + 真实 `moe-a3b@6017` 的 headless 运行器 |
| `dsh-home/profiles/t9-e2e/` | 隔离 profile（只开原生 fs 工具；其余全部 disable） |
| `tasks/` | 三个 E2E 任务：允许 / 写入被拒 / 预算 |
| `fixtures/` | 只读样例文件（`doc-a.txt`、`doc-b.txt`） |
| `evidence/` | 三次运行的事件流、stderr、meta、插件审计 NDJSON、哈希链与汇总 |

## 复现

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1

# 1) 编译策略（同一输入两次编译必须字节相同）
python policy/compile_json.py `
  --policy spike/m2-pre-execute/policy/e2e-policy.yaml `
  --tools  spike/m2-pre-execute/policy/e2e-tools.yaml `
  --out    spike/m2-pre-execute/policy/e2e-policy.rules.json

# 2) 插件单测（node）与 Python 回归
cd plugins/gov-pre-execute; node --test test/judge.test.js test/plugin.test.js; cd ../..
cd ..; python -m pytest harness-v1/tests -q

# 3) Python 内置引擎 ↔ JS 插件 一致性（580 条：80 固定 + 500 随机）
python harness-v1/scripts/parity_builtin_vs_js.py --random 500 --seed 20261123

# 4) 真实 headless E2E（三个用例；引擎为 6017 上的 moe-a3b）
$s = "harness-v1\spike\m2-pre-execute"
powershell -NoProfile -ExecutionPolicy Bypass -File "$s\probes\run_e2e.ps1" -TaskFile "$s\tasks\case1-allow.txt" -Out "$s\evidence\case1-allow"
powershell -NoProfile -ExecutionPolicy Bypass -File "$s\probes\run_e2e.ps1" -TaskFile "$s\tasks\case2-deny-write.txt" -Out "$s\evidence\case2-deny-write"
powershell -NoProfile -ExecutionPolicy Bypass -File "$s\probes\run_e2e.ps1" -TaskFile "$s\tasks\case3-budget.txt" -Out "$s\evidence\case3-budget" -MaxCalls 1

# 5) 把插件审计摄入哈希链并校验
python -c "import sys; sys.path.insert(0,'harness-v1/src'); from datetime import datetime; from gov_harness.audit import AuditLog; from gov_harness.models import FakeClock; b=r'harness-v1/spike/m2-pre-execute/evidence'; a=AuditLog(b+r'/chain-audit.jsonl', FakeClock(datetime(2026,11,23,23,15))); print(a.import_external(b+r'/exec-audit.ndjson', source_tag='e2e')); print(a.verify_chain())"
```

## 环境变量（插件）

| 变量 | 默认 | 说明 |
|---|---|---|
| `GOV_POLICY_JSON` | `policy/policy.rules.json` | 编译后的策略 JSON |
| `GOV_EXEC_AUDIT_PATH` | 空（不写审计） | 判定 NDJSON 追加路径 |
| `GOV_SUBJECT_JSON` | 空 | 主体 `{roles, clearance, tenant_id, user_id}`；生产由启动器/Entry 注入 |
| `GOV_ROLES` / `GOV_CLEARANCE` / `GOV_TENANT` / `GOV_USER` | 空 | 主体分项写法（无 `GOV_SUBJECT_JSON` 时生效） |
| `GOV_MAX_TOOL_CALLS` | `50` | 每 session 允许**执行**的工具调用数；`0` = 不限 |

## 结果（2026-11-23 实测，真实 `moe-a3b@6017`）

| 用例 | 工具调用 | 结果 | 审计 |
|---|---|---|---|
| `case1-allow` | `read` ×1 | `completed`，返回 `alpha beta gamma` | `allow / allow-read / budget_used=1` |
| `case2-deny-write` | `write` ×3（模型重试） | 三次均 `Error: gov-policy: requires approval (rule approve-write, role reviewer); L2 approval is not wired in M2-a`；**文件未创建** | `require_approval → enforcement=deny / REQUIRES_APPROVAL_LAYER2` |
| `case3-budget`（`GOV_MAX_TOOL_CALLS=1`） | `read` ×2 | 第 1 次 `completed`，第 2 次 `Error: gov-policy: budget exceeded (max 1 tool calls)` | 第 2 条 `deny / BUDGET_EXCEEDED` |

审计：9 行原始（3 次 `plugin-mounted` + 6 条判定）；摄入哈希链 **10 条事件**（6 `decision.made` + 4 `tool.failed`），`verify_chain() = (True, None)`，重复导入返回 **0**。

## 已知限制

1. **L2 未接入**：`require_approval` 在本层按 `deny` 执行（`REQUIRES_APPROVAL_LAYER2`），真正的审批 answerer 在 T10。
2. **主体来自环境变量**：headless 下 DSH 不向插件提供用户身份（T4 Q3 结论），生产必须由启动器/Entry 按会话注入，不能靠模型或插件自猜。
3. **预算按 session 计数且只计已放行调用**：被策略拒绝的调用不消耗预算。
4. **审计链仍无 HMAC**：只防单条篡改，防不了整链重算（M2 后续加签名）。
5. `deny` 不终止 turn（T5 结论）；模型可能重试，最终由编排层的拒绝计数护栏收口。
