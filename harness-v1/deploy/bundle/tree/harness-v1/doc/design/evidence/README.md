# 门禁检查器实证（T-32 / T-23）

> 全部命令在仓库根 `C:\Users\ASUS\Desktop\agent开发项目` 下执行；本目录只放**输出**，输入 profile/gating/env 在 `%TEMP%\gating-drill\`（可用下文命令重建）。

## 复现

```bash
# 0) 真实 profile（多 Agent 全关）→ 期望 PASS / exit 0
python harness-v1/scripts/check_gating.py \
  --profile harness-v1/spike/m2-closed/profile/cordis.patch.yml \
  --report harness-v1/doc/design/evidence/report-closed.json

# 1) 启用 subagent 但不给门禁 → 期望 FAIL / exit 1（GATING_REQUIRED）
python harness-v1/scripts/check_gating.py --profile %TEMP%\gating-drill\profile-enabled.yml

# 2) 启用 + 四项门禁 + 合法 env → 期望 PASS / exit 0
python harness-v1/scripts/check_gating.py \
  --profile %TEMP%\gating-drill\profile-enabled.yml \
  --gating %TEMP%\gating-drill\gating.yaml \
  --env-file %TEMP%\gating-drill\env.valid --explain

# 3) 启用 + 把 budget_scope 改成 session → 期望 FAIL / exit 1（BUDGET_SCOPE_NOT_ROOT）
python harness-v1/scripts/check_gating.py \
  --profile %TEMP%\gating-drill\profile-enabled.yml \
  --gating %TEMP%\gating-drill\gating-bad-scope.yaml \
  --env-file %TEMP%\gating-drill\env.valid
```

## 输出文件

| 文件 | 说明 |
|---|---|
| `run-closed.txt` / `report-closed.json` | 真实 profile：PASS、`multi_agent.enabled=false` |
| `run-enabled-fail.txt` / `report-enabled-fail.json` | 启用但无 gating：`GATING_REQUIRED`、exit 1 |
| `run-enabled-pass.txt` / `report-enabled-pass.json` | 启用 + 四项门禁齐备：PASS、exit 0 |
| `run-enabled-bad-scope.txt` / `report-enabled-bad-scope.json` | 单点门禁不满足：`BUDGET_SCOPE_NOT_ROOT`、exit 1 |

## 注意

- 输入 profile 是**临时副本**，仓库内任何 profile 都没有启用多 Agent 行（已用 `Select-String` 全仓核对）。
- `report.json` 里 `gates.*.reasons` 是给人看的判定依据；`violations` 是机器判据（exit code 由它决定）。

---

## T38：G1/G3 实现取证

见 [`t38-impl.md`](./t38-impl.md)。要点：

- **静态取证**：`dsh-session/lib/index.js:1095/1097/1098`、`dsh-subagent/lib/index.js:106-110`、`541-554`；
- **L1 实现**：`GOV_G1_FINISH_TOOLS` → `DENY_FINISH_SUBAGENT`；`GOV_G3_ROOT_SCOPE` → 按 `root_session_id` 记账；
- **测试**：gov-pre-execute 76/76（新增 21）、pytest 575、回归 15/15；
- **检查器**：`--l1-source` 缺实现 → `G1_NOT_IMPLEMENTED` / `G3_NOT_IMPLEMENTED`。
