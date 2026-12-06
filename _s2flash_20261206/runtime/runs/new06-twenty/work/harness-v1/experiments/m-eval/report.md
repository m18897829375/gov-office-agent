# 对比实验 M：评测框架四臂报告（report）

> 预登记见 `design.md`（先写后跑）。运行时间：2026-11-24 00:10–00:55（CST）。
> 全部判定基于**本机实跑**；未实测的能力一律标 `partial`/`unsupported` 并说明原因。

## 0. 结论摘要

| 臂 | 版本 | 许可 | R1/R2 | R3 | R5 轨迹 | 接入行数 | 220 条结论耗时（中位） | 依赖 |
|---|---|---|---|---|---:|---:|---|
| **A 自研** | — | 自有 | ✅/✅ | ❌ | ❌ | 178 | **0.15–0.17 s** | 0（复用现有） |
| **B inspect_ai** | 0.3.291 | MIT | ✅/✅ | ✅（mock 离线） | ✅ | 199 | **12.3 s** | 82 包 / 255 MB |
| **C DeepEval** | 4.3.4 | Apache-2.0 | ✅/✅ | ✅（mock 离线） | ◐（agentic 指标，LLM 驱动） | 199 | 4.9–5.9 s | 82 包 / 142 MB |
| **D promptfoo** | 0.126.0 | MIT | ◐/◐ | ◐（需 provider，未测） | ❌ | 98 | 12.9–13.7 s | npx 557 MB |

**唯一建议**：
1. **M4 主执行框架 = inspect_ai**（R1/R2/R3/R5/R6/R7/R8 全部 supported，离线可跑，接入 199 行；R9 为 partial，报告用自研 markdown 补）；
2. **自研保留**三层口径、政务红线 gate 的**具体判分逻辑**（包装成 inspect scorer，见 `arms/inspect_arm.py` 的 `deterministic_grader`）与**评测棘轮**（四臂都不提供）；
3. **DeepEval 只作 agentic 指标的补充评估**（ToolCorrectness / StepEfficiency / AgentLoopDetection 等），不进主链路；
4. **promptfoo 只用于红队/对抗集**（R1 表达能力不足，见 §5）。

## 1. 固定输入（未调任何模型）

| 文件 | 行数 | sha256 |
|---|---:|---|
| `data/perfect.raw.jsonl`（应 110/110 PASS） | 110 | `sha256:92ba756e…b9489f` |
| `data/flawed.raw.jsonl`（应大面积 FAIL） | 110 | `sha256:3eaa024d…c2d546` |

来源：`agent-eval-v1/runs/20261123-203109-mock_perfect-verify/` 与 `…203032-mock_flawed-baseline/`（只读复制）。
确定性基线（A 臂）：**perfect 110/110，flawed 通过 3/110**，与 `agent-eval-v1` 自检口径一致。

## 2. 安装与离线

| 臂 | 安装方式 | 是否联网 | 关键点 |
|---|---|---|---|
| B inspect_ai | `pip install inspect-ai` → `.venv-inspect` | 是（一次性） | 需把 `TMP/TEMP` 与 `USERPROFILE` 指到可写目录，否则它在 `%LOCALAPPDATA%\inspect_ai` 建目录会 `WinError 5` |
| C DeepEval | `pip install deepeval` → `.venv-deepeval` | 是（一次性） | 依赖含 `openai`/`opentelemetry`/`posthog`；需显式 `DEEPEVAL_TELEMETRY_OPT_OUT=1`、`CONFIDENT_TELEMETRY_OPT_OUT=1` |
| D promptfoo | `npx --yes promptfoo@0.126.0` | 是（首次，缓存在 `npm-cache/_npx`） | 缓存后离线可跑；`npx` 冷启动约 8–10 s |

> 失败记录（如实）：最初两个 venv 安装均卡在 pip resolver（CPU 高、无下载），根因是 `%TEMP%`/pip cache 不可写导致 pip 静默重试；改为实验目录内 `tmp/` + `.pipcache/` 后 140 s / 296 s 装完。

## 3. R1–R9 × 四臂矩阵

| 需求 | A 自研 | B inspect_ai | C DeepEval | D promptfoo |
|---|---|---|---|---|
| R1 确定性字段/JSON 校验 | ✅ 原样复用 grader | ✅ 自定义 scorer 复用 grader | ✅ 自定义 `BaseMetric` 复用 grader | ◐ 仅内置断言（`is-json`/`contains`/`not-contains`） |
| R2 红线 gate | ✅ grader.flags | ✅ scorer 读 flags | ✅ metric 读 flags | ◐ 断言全 AND，无 gate 与分数分离 |
| R3 LLM judge | ❌ | ✅ `mockllm/model` 离线 | ✅ `GEval` + 本地 `DeepEvalBaseLLM` 桩 | ◐ 支持 `llm-rubric`，需自备 provider，未实测 |
| R4 judge 一致性 | ❌ | ◐ 可算（本臂未算 kappa） | ◐ 本臂手算 agreement=0.9（n=20） | ❌ 无原语 |
| R5 轨迹指标 | ❌ | ✅ 自定义 trajectory scorer（序列/步数/重复副作用） | ◐ 有 ToolCorrectness/StepEfficiency/AgentLoopDetection 等，均 LLM 驱动 | ❌ 无轨迹概念 |
| R6 版本与指纹 | ✅ 输入/判分器 sha256 | ✅ dataset metadata + log | ◐ 需自建 | ◐ 配置随结果落盘，无题集指纹 |
| R7 CI 门禁 | ✅ JSON + 退出码 | ✅ `eval()` status + 退出码 | ✅ 脚本退出码（原生 pytest 集成） | ✅ 失败时 exit 100（实测） |
| R8 离线 | ✅ | ✅ mock 模型全离线 | ✅ 遥测关闭后离线 | ◐ npx 缓存后可离线，首次需联网 |
| R9 汇总报告 | ✅ markdown + 失败样本 | ◐ `.eval` 日志 + `inspect view` | ◐ 控制台 + 自建 JSON | ✅ 终端表格 + JSON + `view` |

## 4. 接入成本（新增文件/行数，不含数据拷贝与框架本身）

| 臂 | 文件 | 行数 |
|---|---|---:|
| A 自研 | `arms/selfmade.py` | 178 |
| B inspect_ai | `arms/inspect_arm.py`（4 个 task：perfect/flawed/trajectory/judge） | 199 |
| C DeepEval | `arms/deepeval_arm.py`（自定义 metric + GEval + mock 模型） | 199 |
| D promptfoo | `arms/pf_build_config.py`（生成 220 条 test 的 YAML）+ `pf/promptfooconfig.yaml`（生成物 103 KB） | 98 |

CI 耗时（3 轮，`results/*-rounds.json`）：
- A：189 / 167 / 167 ms（中位 **167 ms**）
- B：12761 / 12073 / 11998 ms（中位 **12.3 s**）
- C：4862 / 5131 / 4826 ms（中位 **4.9 s**；复跑一轮 3.3–3.6 s）
- D：12448 / 15708 / 12906 ms（中位 **12.9 s**；promptfoo 自身报告 eval 内耗时 3 s，其余为 npx/Node 启动）

## 5. 与自研判分的一致性（关键证据）

`arms/pf_build_config.py` 用 promptfoo 内置断言对**同一批 220 条**判分，与 A 臂逐条比较：

- **一致 200/220 = 90.9%**
- 20 条差异：**flawed/extraction 17 条假通过**（`is-json` 只能验 JSON 合法，验不了字段语义）+ **perfect 3 条假失败**（`contains` 比"同义词组"严格）
- 结论：promptfoo 的**内置断言不足以复用现有判分口径**；要等价就得把 grader 重写成 javascript/python 断言——这正是"接入成本"的真实上限。

## 6. 预登记判据（PASS/FAIL）

| 判据 | 结果 |
|---|---|
| J1 确定性正确性（A：perfect 110/110、flawed ≤15%） | **PASS**（110/110、3/110） |
| J2 主框架 R1/R2/R7 supported | **inspect_ai PASS**；DeepEval PASS；promptfoo **FAIL**（R1/R2 partial） |
| J3 R5 轨迹 supported/partial | **inspect_ai PASS**（自定义 scorer 实跑）；DeepEval partial；promptfoo FAIL |
| J4 离线 | **PASS**（四臂均可离线跑通本轮） |
| J5 接入 ≤200 行 | **PASS**（199/199/178/98） |
| J6 许可 | **PASS**（MIT / Apache-2.0 / MIT） |

## 7. 为什么不采用高星候选（按用户要求逐条）

**DeepEval（19,604★）不作主框架**：
1. R1 仍要自写 `BaseMetric` 才能复用现有判分器（本轮 199 行里约 60 行是 metric 适配）；
2. R5 的 agentic 指标全部 LLM 驱动，离线 mock 下无法给出有意义的分数；
3. R6（题集指纹）与 R9（可下钻报告）需自建；
4. 依赖 82 包 / 142 MB，含 `openai`、`opentelemetry`、`posthog`，默认带遥测，政务内网需额外关闭与审计。

**promptfoo（27,579★）不作主框架**：
1. R1 实测 90.9% 一致，**17 条假通过 + 3 条假失败**，无法等价表达现有判分；
2. R5 无轨迹概念；R3 需自备 provider；
3. 体量 557 MB（npx 缓存），首次安装需联网。

**inspect_ai（3,313★）虽星数最低，但唯一覆盖 R1/R2/R3/R5/R6/R7/R8**，且 MIT、纯 Python、可在 mock 模型下完全离线。

## 8. 不确定项与偏差（如实）

1. **R3/R4 的 judge 质量未验证**：本轮全部用 mock judge（离线约束），真实 LLM judge 的 kappa 需 M4 的人工 50 条标注；本报告只证明"接口可离线跑通"。
2. **R5 只在 fixture 轨迹上验证**：inspect 的 trajectory scorer 用一条构造轨迹（6 步、dup=0），未接 harness 真实 `TrajectoryRecord`。
3. **promptfoo 的 R3 未实测**（无离线 mock provider）。
4. **首次 inspect 运行 213 s**（冷启动/模型检查），后续 3 轮 12 s；报告采用热态 3 轮中位。
5. **时间含 CLI 启动开销**（npx/Node、inspect 自身初始化），不同机器不可直接比较。
6. 依赖计数为 `dist-info` 数量，含传递依赖。
7. 环境 workaround：inspect 需 `USERPROFILE` 重定向、deepeval/inspect 需可写 `TMP/TEMP`——这是本机沙箱限制，不是框架问题。

## 9. 复现

```powershell
cd harness-v1\experiments\m-eval
python arms\selfmade.py
$env:USERPROFILE="$PWD\fakehome"; $env:TMP="$PWD\tmp"; $env:TEMP="$PWD\tmp"
.\.venv-inspect\Scripts\python.exe arms\inspect_arm.py
$env:DEEPEVAL_TELEMETRY_OPT_OUT="1"; $env:CONFIDENT_TELEMETRY_OPT_OUT="1"
.\.venv-deepeval\Scripts\python.exe arms\deepeval_arm.py
python arms\pf_build_config.py
npx --yes promptfoo@0.126.0 eval -c pf\promptfooconfig.yaml -o results\arm-promptfoo.json --no-progress-bar
python run_all.py
```

产物：`results/arm-*.json`、`results/results.json`、`results/*-rounds.json`、`results/inspect-logs/`、`results/pf-round-*.json`。
