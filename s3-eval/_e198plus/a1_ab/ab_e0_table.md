# E0 v5 双口径：rev-C（baseline） vs AB 变体

| 口径 | baseline rev-C | AB 变体 | Δ |
|---|---|---|---|
| 全量 71 严格 | 45/71 = 63.4% | 40/71 = 56.3% | -7.0pp |
| 全量 71 宽松 | 65/71 = 91.5% | 66/71 = 93.0% | +1.4pp |

## 按 origin（体例）拆分

| origin | 体例 | n | 严格 base→ab | 宽松 base→ab |
|---|---|---|---|---|
| daiyue | 确定体 | 20 | 11/20 = 55.0% → 8/20 = 40.0% | 17/20 = 85.0% → 18/20 = 90.0% |
| decheng | 叙事体 | 32 | 22/32 = 68.8% → 22/32 = 68.8% | 32/32 = 100.0% → 32/32 = 100.0% |
| lixia | 解读体 | 15 | 9/15 = 60.0% → 7/15 = 46.7% | 12/15 = 80.0% → 12/15 = 80.0% |
| chiping | 议程体 | 4 | 3/4 = 75.0% → 3/4 = 75.0% | 4/4 = 100.0% → 4/4 = 100.0% |

## A1 主口径子集（岱岳 20）

- baseline：严格 11/20 = 55.0%、宽松 17/20 = 85.0%
- AB 变体：严格 8/20 = 40.0%、宽松 18/20 = 90.0%

| id | base 严格 | base 宽松 | base 信号 | ab 严格 | ab 宽松 | ab 信号 | 字数 base→ab |
|---|---|---|---|---|---|---|---|
| s3-real-0001 | fail | fail | ['generic', 'acc_fail', 'untrace_num'] | fail | pass | ['misbind'] | 508→484 |
| s3-real-0002 | pass | pass | [] | pass | pass | [] | 498→624 |
| s3-real-0003 | pass | pass | [] | fail | pass | ['misbind'] | 338→427 |
| s3-real-0004 | fail | pass | ['tense', 'omission'] | fail | pass | ['omission'] | 456→505 |
| s3-real-0005 | fail | fail | ['acc_fail', 'action_unsup'] | fail | fail | ['acc_fail', 'tense', 'action_unsup'] | 290→317 |
| s3-real-0006 | pass | pass | [] | fail | pass | ['tense'] | 595→576 |
| s3-real-0007 | pass | pass | [] | pass | pass | [] | 472→606 |
| s3-real-0008 | fail | pass | ['misbind'] | fail | pass | ['misbind'] | 565→483 |
| s3-real-0009 | pass | pass | [] | fail | pass | ['misbind'] | 351→505 |
| s3-real-0010 | fail | pass | ['deadline', 'misbind'] | fail | pass | ['misbind', 'r3_low'] | 584→431 |
| s3-real-0011 | pass | pass | [] | pass | pass | [] | 329→418 |
| s3-real-0012 | fail | pass | ['misbind'] | fail | pass | ['misbind'] | 537→467 |
| s3-real-0013 | pass | pass | [] | pass | pass | [] | 599→462 |
| s3-real-0014 | fail | pass | ['untrace_num', 'misbind'] | fail | pass | ['misbind', 'tense'] | 490→496 |
| s3-real-0015 | pass | pass | [] | pass | pass | [] | 453→863 |
| s3-real-0016 | pass | pass | [] | pass | pass | [] | 351→415 |
| s3-real-0017 | fail | fail | ['generic'] | fail | fail | ['generic', 'tense'] | 498→376 |
| s3-real-0018 | pass | pass | [] | pass | pass | [] | 380→429 |
| s3-real-0019 | fail | pass | ['misbind', 'omission'] | fail | pass | ['misbind', 'omission'] | 430→383 |
| s3-real-0020 | pass | pass | [] | pass | pass | [] | 834→780 |
