# 拒绝风暴护栏联动（P1-01 / ④）

> 结论：**能力已在 P0-04 / E144 实现**，本任务不重复造护栏，只做可复跑取证。
> 代码：`tools/deny_storm_drill.py` ｜ 既有实现：`plugins/gov-pre-execute/lib/index.js`
> 既有测试：`plugins/gov-pre-execute/test/deny_guard.test.js`（9 条）

## 1. 护栏链路

```
DSH tools/pre-execute
   └─ plugins/gov-pre-execute/lib/index.js
        ├─ 策略裁决 allow / deny / require_approval
        ├─ 计数键 = root_session_id（E163/G3，子代理继承父）
        ├─ GOV_MAX_DENIES：所有 fail-closed 拒绝都计数（含 BUDGET_EXCEEDED）
        ├─ 达到阈值 → 本次返回 {kind:"cancel", code:"DENY_LIMIT_REACHED"}
        │             + agent.cancel({kind:"hook", reason:"gov_deny_limit"})
        │             + concludeTurn()
        ├─ 会话 tripped → 之后任何调用直接 {kind:"cancel", code:"SESSION_TRIPPED"}
        │             且**不再做策略求值、不再派发**
        └─ 审计 NDJSON：决策行（verdict/enforcement/code/deny_count/tripped）
                        + event:"guard-abort"（at:"threshold"）
```

“审计落 blocked”在本项目的口径是：决策行 `tripped=true` + `enforcement=cancel` +
`code=DENY_LIMIT_REACHED`（会话被护栏阻断）。L1 审计行**没有**名为 `blocked` 的字段；
本脚本按真实字段断言，不伪造。

## 2. 可复跑场景

`tools/deny_storm_drill.py` 用同一插件、同一策略跑 `GOV_MAX_DENIES=3`、连续 5 次
`write`（策略裁决 require_approval，L1 无升权 → deny）：

| 调用 | 期望返回 | `deny_count` | `tripped` | 是否派发 |
|---|---|---|---|---|
| #1 | `deny` | 1 | false | 否 |
| #2 | `deny` | 2 | false | 否 |
| #3（阈值） | `cancel` / `DENY_LIMIT_REACHED` | 3 | true | 否 |
| #4 | `cancel` / `SESSION_TRIPPED` | 3 | true | 否 |
| #5 | `cancel` / `SESSION_TRIPPED` | 3 | true | 否 |

同时断言：`agent.cancel` 恰好 1 次；`concludeTurn` 至少 1 次；审计 5 条决策 +
1 条 `guard-abort(at=threshold)`；并复跑插件 9 条既有测试。

## 3. 实跑结果（2026-11-30）

```text
[deny-storm] PASS max_denies=3 calls=5 cancel_at=3 cancel_count=1
             audit_decisions=5 plugin_tests=9/9
```

- 阈值内终止：第 3 次拒绝即 `cancel`，第 4/5 次连策略求值都跳过；
- 派发阻断：5 次调用 `next` 均未调用（`dispatched=false`）；
- 审计可取证：`enforcement=cancel`、`tripped=true`、`code=DENY_LIMIT_REACHED`、
  `event=guard-abort`；
- 既有插件测试：**9 passed / 0 failed**。

原始 JSON：`_wp11_gw/raw/deny-storm.json`。

## 4. 运行

```powershell
cd harness-v1
$env:PYTHONPATH="src"
python tools/deny_storm_drill.py
python tools/deny_storm_drill.py --max-denies 2 --calls 4 --json
node --test plugins/gov-pre-execute/test/deny_guard.test.js
```

## 5. 与 Python 网关的分工（避免误解）

- `GOV_MAX_DENIES` 属于 **DSH L1 插件层**（模型发起的工具调用先过它），
  不是 Python `ToolGateway` 的内部参数；Python 侧没有第二套拒绝计数；
- Python 网关的 `TaskStatus.BLOCKED` 表达的是**任务级**“需要人工接管”
  （verify 失败 / 补偿失败 / 审批过期），与 L1 的**会话级** trip 是两层语义；
- 两者共同保证：L1 在风暴形成前掐断会话，网关在单次调用不确定时 block 任务并留痕。

## 6. 未做 / 边界

- 未重写护栏、未改阈值、未改插件断言；
- 未在真实 DSH 会话里制造 8 连 deny 的 E2E（既有 E144 证据在
  `doc/design/evidence/t38-impl.md`、`doc/design/d-gating.md`）；
- 本机无 `opa`，护栏的策略裁决走编译后的 `policy.rules.json`（与 Python 引擎的
  parity 由 `tools/regression_gate.py` 的编译期一致性覆盖）。
