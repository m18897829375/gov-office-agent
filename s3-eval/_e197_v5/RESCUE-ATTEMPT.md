# 救援尝试（已按裁决回滚）：只读工具截断 JSON 救援

> 状态：**已实现 → 单测通过 → 2 条 ×3 复现 → 按 lead 第 6 条回滚**。
> 现役 `run_agent_eval_v5.py` 已恢复 rev-C 行为（本文件与 `_rescue_rolled_back/` 只作证据留档）。
> 主口径未动：回归断言、阈值、A1/A2/A3 判据一律未改。

---

## 1. 授权要求 vs 实现

| 要求 | 实现 | 结果 |
|---|---|---|
| 仅只读工具启用（read_* / list_* / get_* / task_status） | `is_readonly_tool()` + 截断救援分支 | 已实现 |
| 写工具一律不救援 | `submit_minutes` / `check_draft` 命中即返回 None | 已实现，单测反例通过 |
| 可审计（规则名/截断位置/原文/recovered_calls） | `_rescue={rule,truncated_at,repaired,suffix}` 写进 trajectory + `rescue_events` 写进 meta | 已实现 |
| 单测：nesting/缺闭合/截断 3 正例 + 写工具反例 | `_rescue_rolled_back/_test_rescue.py` | **12/12 PASS**（见 §2） |
| pytest / assert_v5 --offline 不回退 | `assert_v5 --offline` exit 0 | PASS |

## 2. 单测结果（回滚前实测）

```
[PASS] P1 nesting: hit=True name=list_materials
[PASS] P2 missing_close: hit=True name=read_material
[PASS] P3 truncation: hit=True name=read_material rescue={rule:truncated_json_close, at:56, repaired:True}
[PASS] N1 write_tool: hit=False
[PASS] N2 check_draft: hit=False
[PASS] N3 readonly_ok: hit=True name=read_material
[PASS] is_readonly_tool ×6（read/list/get/task_status=True；check_draft/submit_minutes=False）
```

## 3. 2 条 ×3 结果（救援版代码）

| 轮次 | s3-dc-0030 | s3-dc-0032 |
|---|---|---|
| run1 | run_class=ok，**parse_fail=True**，recovered=0 | run_class=ok，**parse_fail=True**，recovered=0 |
| run2 | 同上 | 同上 |
| run3 | 同上 | 同上 |

**6/6 全部 `run_class=ok` 但 `parse_fail=True`，`recovered_calls=0`、`rescue_events=0`**
—— 说明救援**根本没有触发**：两条吐出的裸调用是 `check_draft`，属写工具，按授权规则不救援。

## 4. 为什么「救援后 parse_fail=false」在约束下不可达（两条独立原因）

**原因 1：出问题的工具不是只读工具。**
两条的 step2 原文都是
`<tool_call>{"name": "check_draft", "arguments": {"draft": "{\"decision\":...`。
按授权「写工具一律不救援」→ `recover_tool_call()` 返回 None → 仍然走「无效输出，重试」→
trajectory 里保留 `<tool_call>` 原文 → `parse_fail_of` 的 `hit_tc=True`。

**原因 2：即使救援了，审计字段本身就会让断言为真。**
`score_agent_eval_v5.parse_fail_of()` 的判定是：

```python
hit_tc = "<tool_call" in txt                      # 原文在 trajectory → True
hit_rc = "recovered_tool_call" in txt             # 救援事件在 trajectory → True
rc_meta = meta.get("recovered_calls") or 0        # 救援计数在 meta → 非 0
return {"parse_fail": bool(hit_tc or hit_rc or rc_meta), ...}
```

即：**只要按授权第 2 条做「可审计救援」（记 recovered_calls / recovered_tool_call / 原文），
`parse_fail` 必然为 True**。要让 `parse_fail=false`，只能不记录救援（= 静默修补，违反第 2 条），
或把原文移出 trajectory（= 过滤证据，违反「不许过滤 `<tool_call>` 文本外泄」）。
离线验证：构造一条含 `recovered_tool_call` 的 trajectory + `recovered_calls=1`，
`parse_fail_of` 返回 **True**。

## 5. 回归 27 条（救援版代码重跑，24 个 item / 27 条断言）

```
回归（救援版代码跑 27 条断言）: 24 / 27
  FAIL s3-dc-0030  parse_fail=True
  FAIL s3-dc-0032  parse_fail=True
  FAIL s3-real-0004  generic=True
```

- dc-0030/0032：与本报告主线一致（稳定复现，非抖动）。
- **s3-real-0004 是本次重跑新出现的 `generic` 失败**（模型这次把单位写成「各相关部门」类泛称）。
  说明回归集里**内容信号类断言跨轮不是确定性的**（同一 item 不同 draw 可能 pass/fail）；
  只有 dc-0030/0032 的 `parse_fail` 是稳定缺陷。
- 该 24/27 是**重跑样本**，不替换正式批次 rev-C 的 25/27（正式批次产物未变）。

## 6. 裁决执行：回滚

按 lead 第 6 条「若救援后仍复现或写工具被误救援：立即回滚，按 25/27 + 模型侧稳定缺陷定稿」：

- 已从 `run_agent_eval_v5.py` 移除救援块（`is_readonly_tool` / `_json_scan_state` /
  `_repair_truncated_json` / 救援分支 / `rescue_events` 审计字段），恢复 rev-C 的
  `recover_tool_call()` 原实现；
- 回滚后 `--selfcheck` PASS、`assert_v5.py --offline` **exit 0**、`recover_tool_call` 对正常调用
  与失败原文的行为与 rev-C 一致；
- 救援实现原文归档：`_e197_v5/_rescue_rolled_back/rescue_block.py.txt`；
  单测归档：`_e197_v5/_rescue_rolled_back/_test_rescue.py`。

## 7. 最终定稿口径

**回归 25/27**（rev-C 正式批次）：`s3-dc-0030`、`s3-dc-0032` 为**模型侧稳定格式缺陷**
（12/12 复现：lead 6/6 + 本轮 6/6），runner 侧已尽力（重试后正常交付、无数据丢失），
**不做静默修补**；raw 证据保留在 trajectory。其余 25 条通过。
