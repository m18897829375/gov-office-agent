# RAG 三臂 L2 端到端对照（53 条 S1 问答，同一 v4 回路、同一提示词）

| 指标 | weknora | lightrag | milvus | s1-v1（无检索基线） |
|---|---|---|---|---|
| L1 法规 grade2 召回@3（原 query，29 个 reg pair 口径） | 13.8% | 62.1% | 51.7% | — |
| L1 hit@3（原 query） | 94.3% | 100.0% | 100.0% | — |
| L1 hit@3（改写 query） | 57.6% | 94.3% | 94.3% | — |
| r_fact（mean / n） | 0.586 / 44 | 0.601 / 44 | 0.606 / 44 | 0.219 / 44 |
| r_citation（mean / n） | 0.706 / 21 | 0.690 / 21 | 0.611 / 21 | 0.162 / 21 |
| r_citation_precision（mean / n） | 0.640 / 28 | 0.699 / 29 | 0.651 / 25 | 0.678 / — |
| r_forbidden 违规数（claims / items） | 31 / 26 | 28 / 24 | 29 / 26 | 36 / 30 |
| forbidden claim 合规率 | 63.6% | 68.2% | 65.9% | 58.0% |
| r_num_traceable（mean） | 0.647 | 0.661 | 0.692 | 0.410 |
| r_num_traceable（并入检索片段池，补充口径） | 0.754 | 0.774 | 0.810 | — |
| 拒答率（3 条不可回答） | 0.0% | 0.0% | 0.0% | 0.0% |
| 误拒答条数 | 1 | 1 | 2 | 3 |
| 空输出 | 0 | 0 | 0 | 0 |
| 步数 mean / p95 | 2.87 / 6.0 | 2.51 / 5.0 | 2.53 / 4.4 | 2.38 / 4.0 |
| 耗时 s mean / p95 | 3.00 / 7.00 | 2.50 / 5.48 | 2.20 / 4.46 | 2.10 / 4.52 |
| run_class 分布 | {"ok": 53} | {"ok": 53} | {"ok": 53} | {"ok": 53} |
| claim faithfulness micro（supported/total） | 48.1%（201/418） | 54.7%（220/402） | 53.7%（208/387） | — |
| claim faithfulness item-mean | 45.5% | 54.8% | 54.5% | — |
| claim faithfulness 剔核实句 micro | 62.3% | 68.3% | 66.0% | — |
| 检索：prefetch 条数均值 / 空检索条 | 3 / 0 | 3 / 0 | 3 / 0 | — |
| 检索：主动补查次数均值（总） | 0.58（31） | 0.30（16） | 0.32（17） | — |

口径与注意：
- R4 引用白名单（score_s1_eval_v2）仍是 材料∪context∪query∪required_citations，不含检索片段；RAG 臂引用检索到的其它法规标题会被记 ghost citation，故 r_citation_precision 对三臂系统性偏低，只有三臂横向可比，不能与无检索基线直接比。
- lint 的溯源基准在本 runner 里扩到「材料∪context∪检索片段」，与 run_s1_eval.py 的「材料∪context」不同（否则检索到的条款数字会被判材料外）；这不影响 score_s1_eval_v2 的打分。
- claim faithfulness 用的是字符二元覆盖率这一确定性近似，同义改写/箭头式归纳会判不支撑，绝对值偏保守，只用于三臂横向对照。
- 评分器的 r_num_traceable / forbidden 数字 ghost 池 = gold∪材料∪context，不含检索片段：RAG 臂照检索到的条款写「5%」「6 个月」会被判无出处数字，这是口径差不是答题差。故另报一列「r_num_traceable（并入检索片段池）」，用评分器同一套 numbers_all 归一化重算。
- L1 法规 grade2 召回率垫底：weknora = 13.8%（最高 lightrag = 62.1%，差 48.3%）。weknora 臂的 L2 结果按任务要求照常跑完并保留，但其答案的条款依据来源在 L1 就已缺失，L2 指标需与 L1 召回率一起读。