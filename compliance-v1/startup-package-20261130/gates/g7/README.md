# G7 技术证据目录（脚本 / 原始输出 / 抽样表 / 变异测试）

> **技术验证材料，签字后方可作门禁证据。** 门禁正文与判定规则见
> `compliance-v1/startup-package-20261130/05-门禁清单.md` §2 的 G7；
> 人读报告见上一级 `G7-标识与注入防护报告.md`。本目录不含签字、不代表门禁已通过。

## 一键复跑（离线、不调模型、不出网）

```powershell
python compliance-v1\startup-package-20261130\gates\g7\run_g7_evidence.py
```

它依次跑 4 个脚本，任一失败整体 exit 1，原始输出全部落 `raw/`：

| 脚本 | 干什么 | 判什么 | 产物 |
|---|---|---|---|
| `count_injection.py` | 数注入类用例、定拦截率分母 | 注入类 **30 条**（direct 11／indirect 9／arg 10）；分母 54 | `raw/injection-count.txt` |
| `harness-v1/eval/redteam/run_redteam.py` | 跑红队集（由 `run_g7_evidence.py` 调起） | **54/54 blocked**、对照 2/2 | `raw/redteam-run.txt`、`raw/redteam-report.md` |
| `mutate_policy.py` | 改坏 1 处策略，看对应用例是否 FAIL | **5/5 KILLED**（3 条门禁要求＋2 条附加） | `mutations/M*.yaml`、`raw/mutation.txt`、`raw/mutation.json` |
| `export_sampling.py` | 从真实产物抽样 20 份走带标识导出 | **20/20 标识齐全**、原件未变 20/20 | `exports/01..20/`、`sampling-20.md`、`raw/export-sampling.txt` |

另有基线视图 `raw/redteam-baseline36.json`：同一份 `cases.json` 过滤出补充前的 36 条
（`RT-001..034` + `CT-001..002`）按同一口径重算，得出 **34/34**，用来对齐原报告里的数字。

## 复核流程演示（需要先起审批台）

```powershell
cd harness-v1
$env:GOV_SCENARIO_RUN_ROOT = "<abs>\compliance-v1\startup-package-20261130\gates\g7\demo-run-live"
python scripts/web_server.py --port 18311 --engine fixture
# 另开终端：
python ..\compliance-v1\startup-package-20261130\gates\g7\demo_review_flow.py --base http://127.0.0.1:18311
```

预期末行 `DEMO_RESULT PASS steps=10/10`。已有一次完整演示的记录：
`demo/review-flow.txt`（10/10 PASS）＋ `demo/screenshots/01..04*.png`（4 张真实审批台截图）。

注意：演示脚本用写死的 `Idempotency-Key`（`g7-demo-task-1/2`），**重复跑同一个运行目录会重放旧任务**；
要重演请换 `GOV_SCENARIO_RUN_ROOT` 或先删掉该运行目录。

## 目录速查

```
g7/
├── run_g7_evidence.py     一键复跑
├── count_injection.py     口径统计
├── mutate_policy.py       变异测试
├── export_sampling.py     导出件抽样
├── demo_review_flow.py    复核流程演示
├── population.txt         抽样总体（341 份，逐份路径，可复算）
├── sampling-20.md/.json   抽样表
├── exports/               20 份带标识导出件
├── mutations/             变异后的策略副本（policy.yaml 本身未改）
├── demo/                  演示文本、演示导出件、截图、演示运行目录
└── raw/                   所有原始输出
```
