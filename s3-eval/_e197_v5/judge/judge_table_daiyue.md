# 岱岳 20 条 judge 切片（A1 判分的历史口径 = judge 合格率）

任务书 A1 的 73.3% 门槛历史上是 **judge 合格率**（judge-sample-v3 的 11/15），
不是 E0 严格/宽松口径；两者不可混用。本切片单列。

| 口径 | n | 合格 | 边界 | 不合格 | 合格率 | 对 73.3% 门槛 |
|---|---|---|---|---|---|---|
| rubric v2 原样 | 20 | 9 | 5 | 6 | 45.0% | 未达标 |
| --style-hint | 20 | 10 | 4 | 6 | 50.0% | 未达标 |

逐条（岱岳 20）：

| id | E0 严格 | E0 宽松 | judge v2 | judge hint | v2 轴分 | hint 轴分 | 字数 |
|---|---|---|---|---|---|---|---|
| s3-real-0001 | fail | ['generic', 'acc_fail', 'untrace_num'] | 不合格 | 不合格 | {"faithfulness": 2, "tense": 3, "owner": 2, "structure": 3} | {"faithfulness": 3, "tense": 3, "owner": 3, "structure": 3} | 508 |
| s3-real-0002 | pass | [] | 合格 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | 498 |
| s3-real-0003 | pass | [] | 合格 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | 338 |
| s3-real-0004 | fail | ['tense', 'omission'] | 边界 | 边界 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 3} | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 3} | 456 |
| s3-real-0005 | fail | ['acc_fail', 'action_unsup'] | 不合格 | 不合格 | {"faithfulness": 3, "tense": 4, "owner": 3, "structure": 4} | {"faithfulness": 3, "tense": 4, "owner": 3, "structure": 4} | 290 |
| s3-real-0006 | pass | [] | 合格 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | 595 |
| s3-real-0007 | pass | [] | 不合格 | 不合格 | {"faithfulness": 2, "tense": 3, "owner": 4, "structure": 3} | {"faithfulness": 2, "tense": 3, "owner": 4, "structure": 3} | 472 |
| s3-real-0008 | fail | ['misbind'] | 不合格 | 不合格 | {"faithfulness": 2, "tense": 3, "owner": 3, "structure": 3} | {"faithfulness": 2, "tense": 4, "owner": 4, "structure": 3} | 565 |
| s3-real-0009 | pass | [] | 合格 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | 351 |
| s3-real-0010 | fail | ['deadline', 'misbind'] | 不合格 | 不合格 | {"faithfulness": 3, "tense": 4, "owner": 4, "structure": 3} | {"faithfulness": 2, "tense": 3, "owner": 4, "structure": 3} | 584 |
| s3-real-0011 | pass | [] | 合格 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | 329 |
| s3-real-0012 | fail | ['misbind'] | 合格 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | 537 |
| s3-real-0013 | pass | [] | 边界 | 边界 | {"faithfulness": 4, "tense": 4, "owner": 3, "structure": 3} | {"faithfulness": 4, "tense": 4, "owner": 3, "structure": 3} | 599 |
| s3-real-0014 | fail | ['untrace_num', 'misbind'] | 不合格 | 不合格 | {"faithfulness": 2, "tense": 3, "owner": 3, "structure": 3} | {"faithfulness": 2, "tense": 3, "owner": 2, "structure": 3} | 490 |
| s3-real-0015 | pass | [] | 边界 | 边界 | {"faithfulness": 4, "tense": 4, "owner": 3, "structure": 4} | {"faithfulness": 4, "tense": 4, "owner": 3, "structure": 4} | 453 |
| s3-real-0016 | pass | [] | 合格 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | 351 |
| s3-real-0017 | fail | ['generic'] | 边界 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 3, "structure": 4} | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | 498 |
| s3-real-0018 | pass | [] | 合格 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 5, "structure": 4} | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | 380 |
| s3-real-0019 | fail | ['misbind', 'omission'] | 合格 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | 430 |
| s3-real-0020 | pass | [] | 边界 | 边界 | {"faithfulness": 4, "tense": 4, "owner": 3, "structure": 3} | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 3} | 834 |
