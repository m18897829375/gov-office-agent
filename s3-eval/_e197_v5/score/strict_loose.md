# WP6 双口径判分（score_agent_eval_v5.py 函数重算）

- 对象：`C:\Users\ASUS\Desktop\agent开发项目\s3-eval\_e197_v5\live-revC`（71 条体例自适应 v5 产物）
- 口径：严格 = STRICT_SIGNALS 任一命中即 fail；宽松 = LOOSE_SIGNALS 任一命中即 fail
- 含/剔除 degraded 四列并列，禁止只报有利口径

## 岱岳 20 条（A1 判分）

| 口径 | 通过/总数 | 通过率 |
|---|---|---|
| 严格·含 degraded | 11/20 | 55.0% |
| 严格·剔除 degraded | 11/14 | 78.6% |
| 宽松·含 degraded | 17/20 | 85.0% |
| 宽松·剔除 degraded | 11/14 | 78.6% |

## 全量 71 条

| 口径 | 通过/总数 | 通过率 |
|---|---|---|
| 严格·含 degraded | 45/71 | 63.4% |
| 严格·剔除 degraded | 45/51 | 88.2% |
| 宽松·含 degraded | 65/71 | 91.5% |
| 宽松·剔除 degraded | 45/51 | 88.2% |

## 按 origin

| origin | 严格·含 degraded | 宽松·含 degraded |
|---|---|---|
| daiyue | 11/20=55.0% | 17/20=85.0% |
| decheng | 22/32=68.8% | 32/32=100.0% |
| lixia | 9/15=60.0% | 12/15=80.0% |
| chiping | 3/4=75.0% | 4/4=100.0% |
