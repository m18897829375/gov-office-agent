# T38 证据：G1/G3 从"声明项"变"实现项"

> 日期：2026-11-24（CST）｜依据：T32/E163 的检查器只校验声明；本任务补 L1 实现与实现检查。
> 全部命令在开发仓 `harness-v1/` 下执行；未启用任何 subagent/team/workflow 行。

## 1. 静态取证（安装版 DSH 0.2.2-rc.5）

路径前缀：`C:/Users/ASUS/AppData/Local/Programs/DeepSeek Harness/resources/app.asar/dsh/node_modules/@deepseek-ai/`

| 事实 | 文件:行 | 摘录 |
|---|---|---|
| `parentSession?: string` | `dsh-session/lib/index.js:1095` | `if (record.parentSession !== void 0 && typeof record.parentSession !== "string") throw ...` |
| `delegationDepth` 校验 | `dsh-session/lib/index.js:1098` | 必须非负安全整数 |
| `origin` 只允许 `"subagent"` | `dsh-session/lib/index.js:1097` | `record.origin !== void 0 && record.origin !== "subagent"` |
| 深度读取 | `dsh-subagent/lib/index.js:106-110` | `Math.max(agent.session.header.delegationDepth ?? 0, agent.options.subagentDepth ?? 0)` |
| 祖先链算法 | `dsh-subagent/lib/index.js:541-554` | `while (header.origin === "subagent" && header.parentSession !== undefined ...)` + `ctx.agents.get(parentId)?.session.header` |
| pre-execute exec 形状 | `dsh-tools/lib/pipeline.js:297-309,386` | 含 `name/arguments/callId/rootCallId/agent` |

**未验证**：跨进程/远程子代理下 `ctx.agents.get()` 是否可解析父 agent；`agent.options.subagentDepth` 在 pre-execute 时是否已设置；provider 侧工具集裁剪能力。

## 2. 实现（`plugins/gov-pre-execute/lib/index.js`）

- `finishMatcher(patterns)`：`GOV_G1_FINISH_TOOLS` 逗号分隔 + `*` 通配；未设置默认 `*finish*`；空串关闭。
- `subagentLineage(agent)`：读 `session.header.{origin,parentSession,delegationDepth}`；经 `agent.ctx.agents.get()` 上溯 root；取不到父 agent → `source="parent-assumed"`；header 缺失 → `header-unavailable`。
- G1：命中 finish 类工具且 `is_subagent` → `deny` / `DENY_FINISH_SUBAGENT` / `rule=gating:g1`；根会话 → `gating.g1="root"`；header 缺失 → 放行 + `g1="root_assumed"`。
- G3：`counter_key = root_session_id`（`GOV_G3_ROOT_SCOPE=1` 默认；`=0` 回退 `session.id`）；预算与 deny 计数、`SESSION_TRIPPED` 判定全部按 counter key。
- 审计：每条决策行带 `gating{g1,root_session_id,parent_session_id,source,counter_scope}` 与 `counter_key`；`plugin-mounted` 带 `g1_finish_tools`/`g3_root_scope`。

## 3. 测试结果（本机实跑）

```
node --test test/*.test.js   (gov-pre-execute)
ℹ tests 76  ℹ pass 76  ℹ fail 0        # 原 55 + 新增 21

node --test test/*.test.js   (gov-approval)  → 18/18
node --test test/*.test.js   (gov-shared)    → 8/8

python -m pytest harness-v1/tests -q         → 575 passed   # 原 571 + 4
python harness-v1/eval/gate.py --suite regression → 15/15
```

关键断言（`test/gating.test.js`）：

- 子代理 `finish` → `deny`、`code=DENY_FINISH_SUBAGENT`、审计 `gating.g1="deny"`、`next` 未调用；
- 根会话 `finish` → 放行、`gating.g1="root"`；
- 无 header → 放行、`gating.g1="root_assumed"`；
- `GOV_G1_FINISH_TOOLS=finish` 时 `finish_v2` 不拦；`=""` 时关闭；
- `GOV_MAX_TOOL_CALLS=1`：root 用掉后子代理被 `BUDGET_EXCEEDED`（共享计数）；
- `GOV_G3_ROOT_SCOPE=0`：父子各 1 次额度；
- `GOV_MAX_DENIES=2`：子代理 1 次拒绝 + root 1 次拒绝 → 第二次直接 `cancel`/`DENY_LIMIT_REACHED`（证明按 root 聚合）。

## 4. 检查器升级（`scripts/check_gating.py`）

```
$ python scripts/check_gating.py --profile <真实 m2-closed profile> --explain
  check g1_implemented = True
  check g3_implemented = True
[gating] PASS   (exit 0)
```

只写声明、不实现（`--l1-source` 指向无标记的 stub）时：

```
[gating] FAIL (2 violation(s))
  - G1_NOT_IMPLEMENTED [finish_orchestrator_only]: L1 pre-execute must implement finish interception ...
  - G3_NOT_IMPLEMENTED [root_scope_budget]: L1 pre-execute must implement root-scoped accounting ...
```

对应 pytest：`test_declaration_without_implementation_fails`、`test_partial_implementation_only_g1_fails_g3`。

## 5. 发布注意

`deploy/bundle/tree/harness-v1/plugins/gov-pre-execute/lib/index.js` 已 **stale**（本轮改了 L1 实现）。
发布前需按 T37 流程重建三套 bundle 并重跑 `sha256sum -c` 与 Linux `install.sh --offline --verify`。
