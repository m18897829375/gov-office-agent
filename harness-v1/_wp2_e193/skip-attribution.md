# 15 条 skip 归因（只读分析）

- 采集时间：2026-11-30
- 命令：`$env:PYTHONPATH="src"; python -m pytest -q -rs`（`python 3.11.8`）
- 基线：`776 passed, 15 skipped in 88.97s`（0 failed）
- 版本控制：`git status` → `fatal: not a git repository`，项目非 git 仓库；文件清单改用
  `Get-ChildItem tests -Recurse -Filter *.py`（共 55 个 .py，含 conftest/helpers）。
- 只读约束：未修改任何测试 / skip 标记 / 未安装依赖。文中"清零验证"一节用**临时目录联接（junction）**做证据，
  验证后已删除，目标目录与测试文件均未改动。

## 一、15 条明细

`HARNESS = harness-v1`，`REPO = C:\Users\ASUS\Desktop\agent开发项目`。
两条 skip 依据都落在**同级项目 `REPO\agent-eval-v1` 是否存在**上：

- `tests/test_gate.py:29-32` 模块级 `pytestmark = skipif(not (PERFECT.is_file() and FLAWED.is_file()))`
  - `PERFECT = REPO\agent-eval-v1\runs\20261123-203109-mock_perfect-verify\raw.jsonl`
  - `FLAWED  = REPO\agent-eval-v1\runs\20261123-203032-mock_flawed-baseline\raw.jsonl`
- `tests/test_slo.py:164` 单测级 `skipif(not PERFECT.is_file())`

而 `REPO\agent-eval-v1` 在本机**不存在**，只有 `harness-v1\deploy\bundle\tree\agent-eval-v1\`（打包产物）里有这两套 raw.jsonl
（各 110 行）、`data/{policy_qa,proofread,extraction}.jsonl`、`graders.py`、`config.json`、`grades.jsonl`。
`eval/gate.py:50` 的 `DEFAULT_DATASET = REPO / "agent-eval-v1"` 也指向同一个不存在的同级目录。

| # | nodeid（tests/…） | 文件:行 | reason | 归因（固定枚举） | 清零条件 | 值得吗 |
|---|---|---|---|---|---|---|
| 1 | test_gate.py::test_perfect_predictions_pass | test_gate.py:82 | agent-eval-v1 固定预测集缺失（只读依赖） | 可选依赖未安装 | 提供 `REPO\agent-eval-v1\runs\20261123-203109-mock_perfect-verify\raw.jsonl`（整目录即可） | 值得：直接断言 110/110 + 0 红线 + format pass_rate=1.0，是 M4 门禁主路径 |
| 2 | test_gate.py::test_flawed_predictions_fail_with_red_line_first | test_gate.py:91 | 同上 | 可选依赖未安装 | 同上 + `runs\20261123-203032-mock_flawed-baseline\raw.jsonl` | 值得：唯一覆盖「红线优先于通过率」的判定优先级 |
| 3 | test_gate.py::test_cli_exit_codes_and_report_files | test_gate.py:99 | 同上 | 可选依赖未安装 | 同上（需 FLAWED） | 值得：覆盖 CLI 退出码 + report.md/report.json 落盘，外部契约 |
| 4 | test_gate.py::test_unknown_prediction_fails | test_gate.py:109 | 同上 | 可选依赖未安装（次级：模块级 skipif 误伤） | 仅需 `agent-eval-v1\data\` + `graders.py`（不读两套预测集） | 值得但便宜：断言 unknown id → FAIL，属 fail-closed 关键口径 |
| 5 | test_gate.py::test_thresholds_missing_failclosed | test_gate.py:120 | 同上 | 可选依赖未安装（次级：模块级 skipif 误伤） | 同上；该用例走 missing thresholds → exit 2，实际不读 raw.jsonl | 值得：fail-closed 退出码 2 的唯一定量断言 |
| 6 | test_gate.py::test_pass_k_reports_trials_insufficient | test_gate.py:135 | 同上 | 可选依赖未安装 | 同 #1（perfect payload） | 值得：pass^k 在单 trial 下不得虚报（k=3/eligible=0） |
| 7 | test_gate.py::test_trajectory_metrics_basic | test_gate.py:144 | 同上 | 可选依赖未安装（次级：模块级 skipif 误伤） | 仅需 `agent-eval-v1\data\` + `graders.py`；用例本身全用 `tmp_path` 构造记录 | 值得且最便宜：retry/duplicate/scope 三口径的核心单测 |
| 8 | test_gate.py::test_trajectory_invalid_record_counted_not_silently_dropped | test_gate.py:170 | 同上 | 可选依赖未安装（次级：模块级 skipif 误伤） | 同上 | 值得：非法记录不得静默丢弃 |
| 9 | test_gate.py::test_duplicate_side_effects_detected | test_gate.py:180 | 同上 | 可选依赖未安装（次级：模块级 skipif 误伤） | 同上 | 值得：重复副作用检出正例 |
| 10 | test_gate.py::test_dedup_hit_is_not_duplicate | test_gate.py:189 | 同上 | 可选依赖未安装（次级：模块级 skipif 误伤） | 同上 | 值得：dedup 命中不得误判重复 |
| 11 | test_gate.py::test_denied_calls_never_count_as_duplicate | test_gate.py:199 | 同上 | 可选依赖未安装（次级：模块级 skipif 误伤） | 同上 | 值得：deny 调用不计重复 |
| 12 | test_gate.py::test_default_duplicate_scope_is_conservative | test_gate.py:208 | 同上 | 可选依赖未安装（次级：模块级 skipif 误伤） | 同上 | 值得：未声明 write_tools 时保守口径（fail-closed） |
| 13 | test_gate.py::test_gate_hard_fails_on_trajectory_duplicate | test_gate.py:219 | 同上 | 可选依赖未安装 | 同 #1（perfect payload）+ 轨迹文件 | 值得：gate 硬失败联动，唯一跨"轨迹→门禁"的集成测 |
| 14 | test_gate.py::test_regressions_suite_passes_and_meets_min_cases | test_gate.py:240 | 同上 | 可选依赖未安装（次级：模块级 skipif 误伤） | 仅需 `agent-eval-v1\data\` + `graders.py`（`--suite regression` 不读 PERFECT） | 值得：永久回归套件 ≥10 例 + REG-005/011/012/013 齐备 |
| 15 | test_slo.py::test_gate_mock_predictions_do_not_fail_on_slo | test_slo.py:164 | agent-eval-v1 mock run 不存在 | 可选依赖未安装 | 提供 `REPO\agent-eval-v1\runs\20261123-203109-mock_perfect-verify\raw.jsonl` | 值得：唯一验"mock 预测集不得因 SLO 判 FAIL"+报告含「系统级（SLO）」小节 |

## 二、汇总统计

**按类计数（固定枚举）**

| 枚举 | 条数 | 占比 |
|---|---|---|
| 可选依赖未安装（外部只读数据产物 `agent-eval-v1` 未就位） | 15 | 100% |
| 平台限制（Windows/无 systemd 等） | 0 | 0% |
| 环境变量开关未开 | 0 | 0% |
| 需要外部服务（GPU/网络/Docker） | 0 | 0% |
| 设计性跳过（慢测等） | 0 | 0% |
| **合计** | **15** | **100%** |

> 枚举说明：这 15 条的真实成因是"同级只读数据产物缺失"，最贴近的固定枚举是 **可选依赖未安装**；
> 建议把枚举补一类「外部只读数据产物缺失」，以免与 `pip install X` 型依赖混淆——本组**装任何包都不会清零**。

**按文件**

| 文件 | 条数 | 触发点 |
|---|---|---|
| tests/test_gate.py | 14 | 模块级 `pytestmark`（第 29–32 行），一处开关连带 14 条 |
| tests/test_slo.py | 1 | 单测装饰器（第 164 行） |

**次级归因（值得单独记一笔）**

| 维度 | 条数 | 说明 |
|---|---|---|
| 真正需要两套固定预测集 raw.jsonl | 6 | #1 #2 #3 #6 #13 #15 |
| 只需要 `agent-eval-v1\data\` + `graders.py`（模块级 skipif 误伤） | 9 | #4 #5 #7 #8 #9 #10 #11 #12 #14 |
| 其中纯 `tmp_path` 构造、零外部数据需求 | 6 | #7 #8 #9 #10 #11 #12 |

即：**9/15 是被一处模块级 skipif「连带」掉的**，只要 `agent-eval-v1` 目录一出现，它们全部立即生效。

**套件内其他 skip 标记（本机均未触发，不计入 15）**：`test_bundle_manifest.py:62/124/135/159/170`、
`test_context_probes.py:77/104/113`、`test_gating_check.py:185`、`test_obs_join.py:1116/1153`、
`test_supply_audit.py:37/38`、`test_supply_gate_wiring.py:104` —— 对应数据/产物本机都在，条件已满足。

## 三、清零验证（不改测试、不装依赖）

用目录联接把打包产物映射成测试期望的同级目录，跑完即删：

```powershell
New-Item -ItemType Junction -Path "C:\Users\ASUS\Desktop\agent开发项目\agent-eval-v1" `
         -Target "C:\Users\ASUS\Desktop\agent开发项目\harness-v1\deploy\bundle\tree\agent-eval-v1"
```

| 阶段 | 命令 | 结果 |
|---|---|---|
| 清零后（两个文件） | `pytest tests/test_gate.py tests/test_slo.py -q -rs` | **24 passed**，0 skipped |
| 清零后（全量） | `pytest -q` | **791 passed in 78.31s**，0 failed，**0 skipped** |
| 删除联接后复原 | `pytest tests/test_gate.py tests/test_slo.py -q -rs` | 9 passed, **15 skipped**（回到基线） |

结论：**15 条全部可清零，且清零后必然全绿**（791 = 776 + 15），无需改一行测试代码。
`git` 不可用不影响该结论——判据是 `Test-Path` 与 pytest 输出，不使用 git。

## 四、要清零需要的条件（一句话版）

只需一条：**让 `C:\Users\ASUS\Desktop\agent开发项目\agent-eval-v1` 存在**（复制或联接
`harness-v1\deploy\bundle\tree\agent-eval-v1`，至少含 `data/`、`graders.py`、`runs/20261123-203109-mock_perfect-verify/raw.jsonl`、
`runs/20261123-203032-mock_flawed-baseline/raw.jsonl`）。不涉及 pip、GPU、网络、Docker、环境变量。

## 五、推荐清零的几条

推荐**全清（15 条，一条命令）**，其中优先理由最强的 6 条：

1. `test_gate.py:82` `test_perfect_predictions_pass` —— M4 门禁主路径，110 例全过 + 0 红线，是"门禁结论可信"的根断言。
2. `test_gate.py:91` `test_flawed_predictions_fail_with_red_line_first` —— 红线优先级，错判会让劣质答案混过门禁。
3. `test_gate.py:99` `test_cli_exit_codes_and_report_files` —— CLI 退出码与报告文件属对外契约，回归成本最高。
4. `test_gate.py:219` `test_gate_hard_fails_on_trajectory_duplicate` —— 唯一"轨迹指标 → 门禁硬失败"的联动测。
5. `test_gate.py:240` `test_regressions_suite_passes_and_meets_min_cases` —— 校验 05 §5 的永久回归套件（≥10 例、关键 REG 齐备）。
6. `test_slo.py:164` `test_gate_mock_predictions_do_not_fail_on_slo` —— 防止 mock 数据误报 SLO FAIL 的唯一守门测。

理由汇总：代价是 **0 依赖安装 + 1 条文件系统操作**，收益是 **M4 门禁（判分/红线/pass^k/轨迹/回归/SLO 联动）从 0 覆盖变成 15 条真断言**，
且当前 `eval/gate.py` 在这台机器上等于"零测试保护"，风险与代价严重不对称。若不愿在仓库外建目录，
长期方案是让 `gate.DEFAULT_DATASET` / 测试的 `REPO` 支持 `HARNESS/deploy/bundle/tree` 回退或 `AGENT_EVAL_ROOT` 环境变量
（**这属于改代码，超出本次只读分析范围，仅作建议**）。
