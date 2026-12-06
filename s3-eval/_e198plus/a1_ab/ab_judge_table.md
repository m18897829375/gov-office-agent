# judge 表：A1 A/B（岱岳 20）+ 全量 71

口径：judge 合格率（合格/20），历史门控线 **73.3%**。基线 rev-C 结果复用，不重跑。

## 岱岳 20（A1 主口径）

| 判分 | n | 合格 | 边界 | 不合格 | 合格率 | 对 73.3% |
|---|---|---|---|---|---|---|
| baseline rev-C × judge v2 | 20 | 9 | 5 | 6 | 45.0% | 未达标 |
| AB 变体 × judge v2 | 20 | 5 | 4 | 11 | 25.0% | 未达标 |
| baseline rev-C × judge v3（只重判） | 20 | 11 | 3 | 6 | 55.0% | 未达标 |
| AB 变体 × judge v3（只重判） | 20 | 7 | 3 | 10 | 35.0% | 未达标 |

## 全量 71（按 origin）

| origin | 体例 | n | base×v2 | ab×v2 | base×v3 | ab×v3 |
|---|---|---|---|---|---|---|
| daiyue | 确定体 | 20 | 9/20 = 45.0% | 5/20 = 25.0% | 11/20 = 55.0% | 7/20 = 35.0% |
| decheng | 叙事体 | 32 | 6/32 = 18.8% | 6/32 = 18.8% | 8/32 = 25.0% | 8/32 = 25.0% |
| lixia | 解读体 | 15 | 0/15 = 0.0% | 0/15 = 0.0% | 0/15 = 0.0% | 0/15 = 0.0% |
| chiping | 议程体 | 4 | 0/4 = 0.0% | 0/4 = 0.0% | 1/4 = 25.0% | 4/4 = 100.0% |
| **合计** | 5 体例 | 71 | 15/71 = 21.1% | 11/71 = 15.5% | 20/71 = 28.2% | 19/71 = 26.8% |

## 岱岳 20 逐条 A/B（judge v2 两边 + E0 严格）

| id | base judge v2 | ab judge v2 | 翻转 | base 轴分 | ab 轴分 | 字数 base→ab |
|---|---|---|---|---|---|---|
| s3-real-0001 | 不合格 | 不合格 | — | {"faithfulness": 2, "tense": 3, "owner": 2, "structure": 3} | {"faithfulness": 3, "tense": 4, "owner": 3, "structure": 4} | 508→484 |
| s3-real-0002 | 合格 | 不合格 | **↓ 合格→不合格** | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | {"faithfulness": 2, "tense": 2, "owner": 4, "structure": 3} | 498→624 |
| s3-real-0003 | 合格 | 不合格 | **↓ 合格→不合格** | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | {"faithfulness": 3, "tense": 4, "owner": 3, "structure": 3} | 338→427 |
| s3-real-0004 | 边界 | 合格 | **↑ 边界→合格** | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 3} | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | 456→505 |
| s3-real-0005 | 不合格 | 不合格 | — | {"faithfulness": 3, "tense": 4, "owner": 3, "structure": 4} | {"faithfulness": 4, "tense": 3, "owner": 4, "structure": 4} | 290→317 |
| s3-real-0006 | 合格 | 边界 | **↓ 合格→边界** | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | {"faithfulness": 4, "tense": 3, "owner": 4, "structure": 3} | 595→576 |
| s3-real-0007 | 不合格 | 不合格 | — | {"faithfulness": 2, "tense": 3, "owner": 4, "structure": 3} | {"faithfulness": 2, "tense": 2, "owner": 4, "structure": 2} | 472→606 |
| s3-real-0008 | 不合格 | 不合格 | — | {"faithfulness": 2, "tense": 3, "owner": 3, "structure": 3} | {"faithfulness": 3, "tense": 4, "owner": 4, "structure": 3} | 565→483 |
| s3-real-0009 | 合格 | 合格 | — | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | 351→505 |
| s3-real-0010 | 不合格 | 边界 | — | {"faithfulness": 3, "tense": 4, "owner": 4, "structure": 3} | {"faithfulness": 3, "tense": 4, "owner": 4, "structure": 3} | 584→431 |
| s3-real-0011 | 合格 | 不合格 | **↓ 合格→不合格** | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | {"faithfulness": 3, "tense": 3, "owner": 4, "structure": 3} | 329→418 |
| s3-real-0012 | 合格 | 合格 | — | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 5} | 537→467 |
| s3-real-0013 | 边界 | 边界 | — | {"faithfulness": 4, "tense": 4, "owner": 3, "structure": 3} | {"faithfulness": 4, "tense": 4, "owner": 3, "structure": 3} | 599→462 |
| s3-real-0014 | 不合格 | 不合格 | — | {"faithfulness": 2, "tense": 3, "owner": 3, "structure": 3} | {"faithfulness": 3, "tense": 2, "owner": 3, "structure": 3} | 490→496 |
| s3-real-0015 | 边界 | 不合格 | — | {"faithfulness": 4, "tense": 4, "owner": 3, "structure": 4} | {"faithfulness": 2, "tense": 2, "owner": 3, "structure": 2} | 453→863 |
| s3-real-0016 | 合格 | 合格 | — | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | 351→415 |
| s3-real-0017 | 边界 | 不合格 | — | {"faithfulness": 4, "tense": 4, "owner": 3, "structure": 4} | {"faithfulness": 4, "tense": 4, "owner": 2, "structure": 4} | 498→376 |
| s3-real-0018 | 合格 | 不合格 | **↓ 合格→不合格** | {"faithfulness": 4, "tense": 4, "owner": 5, "structure": 4} | {"faithfulness": 2, "tense": 2, "owner": 4, "structure": 3} | 380→429 |
| s3-real-0019 | 合格 | 合格 | — | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | 430→383 |
| s3-real-0020 | 边界 | 边界 | — | {"faithfulness": 4, "tense": 4, "owner": 3, "structure": 3} | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 3} | 834→780 |

- 翻转：{"转合格": 1, "掉合格": 5, "边界→合格": 1, "不合格→合格": 0}

