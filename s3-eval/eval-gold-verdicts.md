# 评测器基准·人工真值集（lead 定标）说明

> 日期：2026-11-29　｜　定标人：lead（非子代理）　｜　文件：`eval-gold-verdicts.jsonl`（40 条）
> 用途：评测器对比试验（EVALUATOR-BENCH）的真值基准——衡量各候选评测器「判得准不准」

## 一、定标方法

1. **抽样**：从 judge 历史资产（judge-sample-v1/v2/v3 45 条、judge-s12 18 条、judge-rag 20 条）分层抽取 40 条，S1 9 / S2 15 / S3 16，刻意覆盖三态：不合格 27 / 合格 12 / 边界 1。
2. **维度级标签**：每条 5 个字段——`faithfulness`（事实是否忠于材料/金标/真实法规）、`structure`（文种结构/要素/编号）、`citation`（引用文件名与文号是否真实）、`fabrication`（编造类型，19 类细分 + none）、`overall`（合格/不合格/边界）+ `evidence`（一句可复核证据）。
3. **证据驱动**：每条判定前先程序化提取「数字无出处 / 文件名越白名单 / 文号越白名单」清单，再逐条人工核对材料、任务单、金标与法律常识；凡「输出有而金标无」的内容，区分**真实法律/常识补充（不算编造）**与**无依据编造（算）**——典型如 s1-real-0001 的 2/3 表决比例（《民法典》第 278 条真实规定，判不编造）。
4. **修正历史 judge 结论 2 处**：s1-real-0034（judge 原判不合格，实为正确拒答，改判合格）；s2-real-0025（「编造」定性过重是引用可推得，但自造「每季度末报告」机制仍判不合格，理由改写）。
5. **双重属性样本 4 条**（标签误报但另有真问题）：s3-real-0011@a（generic 误报 + 时限编造真）、s3-dc-0007@v3（low_traceability 误报 + 碎条化真）、s2-real-0003（pcode 误报）、s1-real-0034（r_fact 口径误报 + IDK 正确）——用于测评测器的「不误伤」能力。

## 二、构成

| 维度 | 分布 |
|---|---|
| 总评 | 不合格 27 / 合格 12 / 边界 1 |
| 编造类型 | none 16 / org 4 / citation_pcode 2 / number_core 2 / 其余 15 类各 1（title_body、era_mismatch、transcription、time_travel、genre_direction、owner_mismatch、generic、deadline、mechanism、number_area、conclusion、address+channel、mechanism+deadline、citation_pcode+time_travel、org+degenerate、org+parse） |
| 场景 | S1 9（合格 3/不合格 6）、S2 15（合格 4/不合格 11）、S3 16（合格 5/边界 1/不合格 10） |

## 三、已知局限

- 单人定标，存在主观性；每条 evidence 均可独立复核，推翻请指条目。
- 样本来自历史失败资产，不合格占比刻意偏高（测失败检测力）；干净样本 16 条用于测误报率。
- S1 干净样本仅 3 条（该场景历史合格率本就低），S1 维度的精确率置信度较弱。
