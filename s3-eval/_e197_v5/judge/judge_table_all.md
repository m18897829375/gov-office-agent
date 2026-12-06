# judge 校准：rubric v2 原口径 vs --style-hint 口径（全量 71 条）

- 对象：`_e197_v5/live-revB`（rev-B 正式 live 产物）
- judge：`deepseek-chat`，temperature=0，rubric `judge_rubric_v2.md`（脚本强制阶梯推导 overall）
- 未采纳 `--style-hint` 时 rubric 的 S3 `structure` 轴按岱岳体例（「会议确定」起笔+分条）判，
  对叙事/解读/议程体系统性偏严；`--style-hint` 只是在 user prompt 里补一句体例说明，**不改 rubric 文件**。

**rubric v2 原口径**：n=71，合格 15（21.1%）、边界 17、不合格 39、解析失败 0；与 E0 一致 44/71


## 按 origin（v2 原口径）

| origin | n | 合格 | 边界 | 不合格 | 合格率 |
|---|---|---|---|---|---|
| chiping | 4 | 0 | 2 | 2 | 0.0% |
| decheng | 32 | 6 | 9 | 17 | 18.8% |
| lixia | 15 | 0 | 1 | 14 | 0.0% |
| daiyue | 20 | 9 | 5 | 6 | 45.0% |

## 按体例（v2 原口径）

| style | n | 合格 | 边界 | 不合格 | 合格率 |
|---|---|---|---|---|---|
| 议程体 | 4 | 0 | 2 | 2 | 0.0% |
| 叙事体 | 32 | 6 | 9 | 17 | 18.8% |
| 解读体 | 15 | 0 | 1 | 14 | 0.0% |
| 确定体 | 20 | 9 | 5 | 6 | 45.0% |

