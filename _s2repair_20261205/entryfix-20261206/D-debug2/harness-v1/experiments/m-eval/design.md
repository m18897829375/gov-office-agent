# 对比实验 M：评测框架四臂预登记（design）

> 写于运行之前（2026-11-24）。任何与本文件不符的结果，须在 report.md 中单列偏差。
> 依据：`harness-v1/00-选型调研.md` §5 第 6 行、§8；`harness-v1/05-评测与指标体系.md`；`harness-v1/02-缺口与工程项.md` §M。

## 1. 问题

M4 要建"评测棘轮 + CI 门禁"。T1 判定 M = 混合（inspect_ai 主选、DeepEval 补断言、promptfoo 补红队），并标 `compare_experiment_required`。本实验回答：

1. 四个候选（自研 / inspect_ai / DeepEval / promptfoo）各自能表达哪些评测需求？
2. 把同一批固定预测接进去的**最低实现成本**是多少？
3. M4 应该用哪个作为主框架？

## 2. 固定输入（不调模型）

| 文件 | 来源 | 行数 | sha256 |
|---|---|---:|---|
| `data/perfect.raw.jsonl` | `agent-eval-v1/runs/20261123-203109-mock_perfect-verify/raw.jsonl` | 110 | `92ba756e…9489f` |
| `data/flawed.raw.jsonl` | `agent-eval-v1/runs/20261123-203032-mock_flawed-baseline/raw.jsonl` | 110 | `3eaa024d…2d546` |

口径：`perfect` 应 **110/110 PASS**（判分器自检已知）；`flawed` 应大面积 FAIL（已知 0/60、0/30、3/20）。两套预测共用同一题目元数据（`agent-eval-v1/data/*.jsonl` + `kb/corpus.json`），**只读引用**。

## 3. 需求清单（R1–R9）与判定口径

| ID | 需求 | 支持判据 |
|---|---|---|
| R1 | 确定性字段/JSON 校验（schema、必含要点、禁止表述） | 能把现有 grader 原样接入并跑出 110 条结论 |
| R2 | 红线 gate（一票否决，不与权重混算） | 能表达"任一门失败即整体 FAIL"且报告可区分 gate 与分数 |
| R3 | LLM judge 评分（rubric + 0–N） | 框架提供 judge 接口，**且能在无外网时用 mock 模型跑通** |
| R4 | 双路 judge 一致性（agreement/kappa） | 框架自带或 3 行内可算出一致性指标 |
| R5 | **轨迹级指标**（工具序列/步数/延迟/恢复次数/重复副作用） | 能对"非最终答案"的结构化轨迹记录打分 |
| R6 | 数据集版本与指纹 | 运行产物内含题集/配置哈希 |
| R7 | CI 门禁（退出码 + 阈值 + 机器可读报告） | 一条命令给出退出码与 JSON/结构化报告 |
| R8 | 离线可部署（无外网、可 vendor） | 安装与运行均不依赖外部 API |
| R9 | 汇总报告（markdown/HTML + 失败样本可下钻） | 运行后产出可读报告且能定位失败样本 |

判定：`supported`（有可运行证据）/ `partial`（能表达但需自写或需外网）/ `unsupported`。

## 4. 四臂

| 臂 | 实现 | 备注 |
|---|---|---|
| A 自研 | 直接复用 `agent-eval-v1/graders.py` + `common.py`，对两套预测打分并出报告 | 基线；已知 110/110 与大面积 FAIL |
| B inspect_ai | `pip install inspect-ai`；`mockllm/model` 做离线 judge；task/dataset/scorer | 英国政府机构出品，MIT |
| C DeepEval | `pip install deepeval`；自定义确定性 metric + GEval 接口声明（不真调模型） | Apache-2.0 |
| D promptfoo | `npx --yes promptfoo@latest`；`exec:` provider 读固定预测；assert 配置 | MIT；Node 工具，需联网装包 |

## 5. 指标

- R1–R9 覆盖率（每臂每项 supported/partial/unsupported + 证据路径）
- **接入行数**：让该批数据跑通所需新增的文件/行数（不含框架本身与数据拷贝）
- 依赖：包数、是否需要 Node/Java、是否需外网、可 vendor 性
- CI 时间：跑完两批 110 条（共 220 条结论）的墙钟，3 轮取中位
- 许可：引用 `00-选型调研.md` §8，不新增未取数星数

## 6. 判据（预登记，PASS/FAIL 逐条判）

| 判据 | 阈值 |
|---|---|
| J1 确定性正确性 | A 臂 perfect=110/110 且 flawed 通过率 ≤15%（与既有自检一致） |
| J2 R1/R2/R7 可表达 | 任一臂若作主框架，必须三项都 supported |
| J3 R5 轨迹级 | 主框架必须 supported 或 partial 且有明确补足方案 |
| J4 离线 | 主框架必须 R8 supported（无外网可跑） |
| J5 接入成本 | 主框架 ≤200 行（不含数据拷贝） |
| J6 许可 | MIT/Apache-2.0/BSD |

## 7. 轮次与公平性

- 每臂跑 3 轮取中位时间；同一台机器、同一批输入。
- promptfoo 若装不上：记 `unavailable`，**不臆造能力**，并在报告中说明"能力未被否定"。
- 全程不调用任何外部模型 API；judge 一律用 mock/固定桩。
