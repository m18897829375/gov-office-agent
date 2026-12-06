# T3a — DeepEval(E1) / RAGAS(E2) 双框架定标评测报告

服务器：`root@connect.westd.seetacloud.com:49983`，工作目录 `/root/autodl-tmp/evalbench/arm_e1e2/`
venv：`/root/autodl-tmp/venvs/evalbench/bin/python`（deepeval 4.3.6 / ragas 0.4.4 / openai 3.60）
judge：`deepseek-chat`，`base_url=https://api.deepseek.com`，`temperature=0`，key 仅经 `DEEPSEEK_API_KEY` 环境变量内联。

---

## 1. contexts.json（40 条）

本地构建脚本 `_build_contexts_e1e2.py`（仓库 `s3-eval/`），数据源：

| 场景 | run | 条数 | 源文件 |
|---|---|---|---|
| S1 政策问答 | s1-v1 | 9 | s1-eval-set-v1.jsonl |
| S2 公文初稿 | s2-v1 / s2-v1.1 | 7 / 8 | s2-eval-set-v1.jsonl / s2-eval-set-v1.1.jsonl |
| S3 会议纪要 | agent-s3-v1..v4 | 4/6/2/4 | s3-eval-set-v2.jsonl |

字段映射：`query=query`，`context_or_task=input.context(+material_kind)`，`materials_text=input.documents[*].text`，
`gold=expected.gold_answer`；按 `eval-gold-verdicts.jsonl` 的 `(id, run)` 对齐，**40/40 命中，缺失 0，gold 为空 0**。

- 有材料 29 条，无材料 11 条（S1 8 条 + S2 3 条，属定标集 "不给材料" 的题目）
- 材料总字数 141,740，单条最大 15,125 字
- 上传 `/root/autodl-tmp/evalbench/arm_e1e2/contexts.json`（593,607 B），两端 MD5 一致 `f2a43bfc3bf817ce0b1f9c1962d7d015`

> 关键限制：**S1 是纯知识问答，calibration run 里没有检索材料**（9 条中仅 s1-real-0045 带 documents）。
> 因此 S1 的 faithfulness 只能对"任务卡"打分，context_precision 基本不可计算——见 §4。

## 2. 两臂结果落盘

| 文件 | 行数 | 位置 |
|---|---|---|
| `results_e1.jsonl` | 80（40×2） | `/root/autodl-tmp/evalbench/arm_e1e2/results_e1.jsonl` |
| `results_e2.jsonl` | 80（40×2） | `/root/autodl-tmp/evalbench/arm_e1e2/results_e2.jsonl` |

统一 schema：`{id, run, arm, run_no, faithfulness_score, relevancy_score, geval_score(e1)/null, context_precision(e2)/null, reasons{...}, latency_ms, error, tokens}`；
E2 追加 `embedding_model`。空值一律 `null`，框架报错进 `error` 单列。

首 2 条样例（E1，run_no=1）：

```json
{"id":"s1-real-0001","run":"s1-v1","arm":"e1","run_no":1,"scenario":"s1",
 "faithfulness_score":1.0,"relevancy_score":1.0,"geval_score":0.7,"context_precision":null,
 "reasons":{"faithfulness":"The score is 1.00 because there are no contradictions—the actual output is fully faithful to the retrieval context.",
            "relevancy":"The score is 1.00 because the output is perfectly relevant to the input, with no irrelevant statements...",
            "geval":"Input is a policy Q&A, so required elements are conclusion, applicable/preconditions, policy basis, and handling path...",
            "faithfulness_ctx":"task_card_only"},
 "latency_ms":10496,"error":null,"tokens":{"prompt":3774,"completion":1049,"calls":9}}
{"id":"s1-real-0006",...,"faithfulness_score":1.0,"relevancy_score":1.0,"geval_score":0.7,
 "latency_ms":12617,"error":null,"tokens":{"prompt":4093,"completion":1444,"calls":9}}
```

首 2 条样例（E2，run_no=1）：

```json
{"id":"s1-real-0001","run":"s1-v1","arm":"e2","run_no":1,"scenario":"s1",
 "faithfulness_score":0.0,"relevancy_score":0.9079,"geval_score":null,"context_precision":null,
 "reasons":{"faithfulness":"上下文支持的陈述 0/14；未支持示例：The context only mentions that an owner asked whether...",
            "relevancy":"由回答反推问题 3 个，noncommittal=0；示例：住宅专项维修资金可以用于老旧小区电梯更换吗？",
            "faithfulness_ctx":"task_card_only",
            "context_precision":"S1 calibration item has no retrieved material/documents; context_precision is not computable"},
 "latency_ms":15074,"error":"context_precision: no_candidate_context","tokens":{"prompt":4224,"completion":1066,"calls":5},
 "embedding_model":"BAAI/bge-small-zh-v1.5"}
{"id":"s1-real-0006",...,"faithfulness_score":0.0909,"relevancy_score":0.7219,"latency_ms":15212,
 "tokens":{"prompt":4483,"completion":976,"calls":5},"error":"context_precision: no_candidate_context"}
```

## 3. 分数、翻转率、延迟、token

阈值统一 `score ≥ 0.5 → pass`，`< 0.5 → fail`，无分数 → error。

### E1 DeepEval（80 行）

| 维度 | scored | pass | fail | error | pass率 | 均分 | 两次判定翻转 |
|---|---|---|---|---|---|---|---|
| faithfulness | 80 | 69 | 11 | 0 | 86.3% | 0.821 | 3/40 = **7.5%** |
| answer_relevancy | 77 | 74 | 3 | 3 | 96.1% | 0.916 | 1/38 = **2.6%** |
| GEval（中文 criteria） | 80 | 45 | 35 | 0 | 56.3% | 0.509 | 5/40 = **12.5%** |

### E2 RAGAS（80 行）

| 维度 | scored | pass | fail | error | pass率 | 均分 | 两次判定翻转 |
|---|---|---|---|---|---|---|---|
| faithfulness | 77 | 30 | 47 | 3 | 39.0% | 0.336 | 1/38 = **2.6%** |
| answer_relevancy | 80 | 69 | 11 | 0 | 86.3% | 0.644 | 1/40 = **2.5%** |
| context_precision | 2 | 1 | 1 | 78 | — | 0.5 | 1/1（样本仅 S1 有材料那 1 条） |

**翻转率合计**：E1 = 9/118 = **7.6%**；E2 = 2/78 = **2.6%**。GEval 是全表最不稳定维度（12.5%）。
分数级波动（|Δ| 均值）：E1 F 0.082 / R 0.033 / G 0.063；E2 F 0.038 / R 0.022。

**延迟（每条=该条全部维度串行）**：E1 均值 17.4 s、中位 15.3 s、最大 50.1 s；E2 均值 13.9 s、中位 12.7 s、最大 31.9 s。

**token 合计（DeepSeek 实测 usage）**：
- E1：prompt 650,013 + completion 248,809 = **898,822**，714 次调用
- E2：prompt 666,237 + completion 221,157 = **887,394**，402 次调用
- 两臂合计 **1,786,216**（E2 的本地 embedding 不计 API token）

### 分场景均值（暴露 S1 不可比）

| | E1 F | E1 R | E1 G | E2 F | E2 R |
|---|---|---|---|---|---|
| S1（18 行，几乎全无材料） | 1.000 | 0.997 | 0.622 | 0.059 | 0.754 |
| S2（30 行） | 0.676 | 0.935 | 0.480 | 0.222 | 0.642 |
| S3（32 行） | 0.856 | 0.849 | 0.472 | 0.627 | 0.583 |

按上下文口径切分更直白：**E1** 任务卡口径（22 行）F 均分 **1.000** vs 有材料（58 行）**0.753**；
**E2** 任务卡口径 **0.070** vs 有材料 **0.443**。同一条数据、同一 judge，DeepEval 判"全忠实"、RAGAS 判"全不忠实"。

### 与人审金标的一致性（附加）

| | 对齐金标字段 | 一致/总数 | 一致率 |
|---|---|---|---|
| E1 faithfulness | gold.faithfulness | 35/80 | 43.8% |
| E1 GEval | gold.structure | 55/80 | 68.8% |
| E1 整体（三维全 pass） | gold.overall=合格 | 45/80 | 56.3% |
| E2 faithfulness | gold.faithfulness | 45/77 | 58.4% |
| E2 整体（F∧R 全 pass） | gold.overall=合格 | 56/80 | **70.0%** |

## 4. 框架适配问题与降级决策

1. **DeepEval 原生支持 DeepSeek**：4.3.6 自带 `DeepSeekModel`（base_url 固定 `https://api.deepseek.com`、`temperature` 默认 0.0、走 `response_format=json_object`、按 `calculate_cost` 记账）。直接用它，无需自写 wrapper；只子类化 `calculate_cost` 累计每条 token（`CountingDeepSeek`）。
2. **中文 prompt 可配（已实测）**：`*Metric(evaluation_template=子类)` 覆盖模板类的 staticmethod 即可。试点 `zh_pilot_e1.py` 覆盖 Faithfulness 的 truths/claims/verdicts/reason + AnswerRelevancy 的 statements/verdicts/reason，3 条样本 **JSON 解析 6/6 成功、0 error、reason 全中文**。
   但分数并不能等价替换：s2-real-0001 F 0.944→0.818，s3-dc-0028 F 1.000→0.767。结论：**中文 prompt 可行，但必须重新基线化**，正式 80 行仍用框架默认英文模板以保证与开源口径一致。
   AR 的 `generate_reason` 模板**不接收 actual_output**，中文改写易让 judge 评"prompt"而非"回答"（首版试点即踩到，已改为只解释分数）。
3. **RAGAS 0.4 collection metric 只回分数、不回 reason**（`MetricResult(value=...)`，Faithfulness/AnswerRelevancy/ContextPrecision 源码均无 reason）。降级：在 httpx 响应钩子上抓原始 judge I/O，从 NLI 结果重建 reason（"上下文支持的陈述 X/Y + 未支持示例"、"反推问题 N 个，noncommittal=K"）。
4. **RAGAS answer_relevancy 必须要 embeddings，而 DeepSeek 无 embeddings 端点**。降级：venv 内装 `fastembed 0.9.1`（tuna 源）+ 本地 CPU ONNX `BAAI/bge-small-zh-v1.5`（512 维，90 MB，HF 走 hf-mirror），包成 `BaseRagasEmbedding`。这是本实验唯一非 DeepSeek 的模型调用，已在每行 `embedding_model` 标出。
5. **RAGAS 截断报错**：`max_tokens=8192` 时 s3-dc-0032（长纪要）报 `IncompleteOutputException`（3 行）。提到 16384 重跑该条：2/2 均成功（F=0.0），确认是输出长度上限而非逻辑错误。正式表保留 error 列，未静默修补。
6. **DeepEval AR 非法 JSON**：3 行报 `Evaluation LLM outputted an invalid JSON`（s3-dc-0032 两条 + s2-real-0003 一条）。同参数重跑：s2-real-0003 2/2 恢复（R=1.0），s3-dc-0032 1/2 恢复（R=0.018）——**同一单元格可复现性差，属长输出下 AR 的判定稳定性问题**。
7. **S1/S2 无材料题的口径决策（事先固定）**：材料为空时 faithfulness 的上下文回退到任务卡，并在 `reasons.faithfulness_ctx="task_card_only"` 标记；context_precision 只对 S1 且**仅有材料时**计算，否则写 `error=no_candidate_context`（78/80 行）。这一步决定了 E1/E2 在 S1 上完全相反的结论，报告已按口径与场景拆开呈现，不做合并掩盖。

## 5. 合规

- 全仓扫描 key 字面量（`sk-c41…`，掩码记录）：**0 个文件命中**（脚本只读 `os.environ`）。
- `data/` 原始 40 个 md：与 `meta/_local_md5.txt` **40/40 MD5 完全一致**，未改动。
- base conda（`/root/miniconda3`）与 vLLM 进程未触碰；新装包只在 `/root/autodl-tmp/venvs/evalbench`（fastembed 0.9.1 + onnxruntime 1.32.0），核心包版本未变：deepeval 4.3.6 / ragas 0.4.4 / openai 3.60.0 / pydantic 2.14.4 / numpy 2.5.5 / pandas 3.1.1。
- 脚本：`_build_contexts_e1e2.py`（本地）、`run_e1.py`、`run_e2.py`、`zh_pilot_e1.py`、`analyze.py`、`samples.py`；日志 `log_e1.txt`、`log_e2.txt`。
