# judge 抽检对照表（20%，人工核对用）

| # | id | origin | 体例 | judge overall | judge 轴分 | fabrication | conf | E0 严格判定 | E0 信号 | 一致? | 字数 | evidence 摘要 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | s3-cp-0001 | chiping | 议程体 | 边界 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 3} | none | 0.78 | pass | [] | 是 | 151 | 材料载明“剩余未整改图斑共16个(含7个村内广场)”，输出“对剩余16个未整改图斑分类处置”数字可溯源，但漏“含7个村内广场”的构成细节，属边缘不精确。 |
| 2 | s3-dc-0001 | decheng | 叙事体 | 边界 | {"faithfulness": 4, "tense": 4, "owner": 3, "structure": 4} | none | 0.72 | pass | [] | 是 | 377 | 输出写“由区水利局牵头，区等重点部配合”，其中“区等重点部”表述残缺，且材料未明确牵头单位，属归属表述不严谨。 |
| 3 | s3-dc-0006 | decheng | 叙事体 | 不合格 | {"faithfulness": 2, "tense": 2, "owner": 2, "structure": 3} | conclusion+requirement+tense_flip | 0.82 | pass | [] | 否 | 470 | 材料为中共中央政治局会议新闻稿，并非区政府常务会议议题汇报；输出写成“会议听取了中共中央政治局关于2月27日中共中央政治局会议精神的汇报”，主体与层级错位，属结 |
| 4 | s3-dc-0011 | decheng | 叙事体 | 合格 | {"faithfulness": 4, "tense": 5, "owner": 4, "structure": 4} | none | 0.72 | fail | ['omission'] | 否 | 381 | 输出各条均可溯源至材料“三、下一步工作打算”对应段落，如“强化道路巡查养护，加强车辆管控”“集中开展敬老院、医疗机构……重点场所排查”，无编造数字或单位。 |
| 5 | s3-dc-0016 | decheng | 叙事体 | 不合格 | {"faithfulness": 3, "tense": 4, "owner": 2, "structure": 3} | requirement | 0.82 | pass | [] | 否 | 262 | 材料为《习近平法治思想学习问答》摘编与《民营经济促进法》亮点解读，属学习材料，未载明任何单位汇报、牵头单位或责任人；输出以“会议传达了…”起笔后直接“经研究决定 |
| 6 | s3-dc-0021 | decheng | 叙事体 | 不合格 | {"faithfulness": 3, "tense": 2, "owner": 3, "structure": 4} | tense_flip | 0.82 | pass | [] | 否 | 271 | 材料载明“率先开展‘信用容缺信封’改革，建成全市首个动态帮办机构”，属已完成事项；输出写成“加快‘信用容缺信封’改革，建成动态帮办机构”，把已完成事项改为待办， |
| 7 | s3-dc-0026 | decheng | 叙事体 | 不合格 | {"faithfulness": 2, "tense": 3, "owner": 3, "structure": 3} | requirement | 0.82 | pass | [] | 否 | 349 | 材料仅说明《报告》起草过程与内容，未载明任何“经研究决定”的议定事项；输出生造“由区政府办公室牵头，组织相关部门……再论证”“逐项梳理本领域任务……形成可量化、 |
| 8 | s3-lx-0001 | lixia | 解读体 | 不合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 2} | none | 0.82 | pass | [] | 否 | 198 | 开头直接照搬材料自述句“今年以来，全区上下认真贯彻落实…经济社会实现平稳健康发展”，未按任务单要求以“会议确定/会议指出”起笔，缺少会议结论句。 |
| 9 | s3-lx-0006 | lixia | 解读体 | 不合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 2} | none | 0.82 | fail | ['transcribe'] | 是 | 282 | 开头写“今年以来，全区上下按照"项目提升年"部署要求…”，这是材料自述式陈述句，不是“会议确定/会议指出”的会议结论句，不符合会议纪要议定事项的体例。 |
| 10 | s3-lx-0011 | lixia | 解读体 | 边界 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 3} | none | 0.8 | pass | [] | 是 | 220 | 开头写“该目录依据国家及山东省重大行政决策相关法规制度编制……最终确定两项纳入2026年度重大行政决策目录”，属材料自述式陈述，未按体例以“会议确定/会议原则同 |
| 11 | s3-real-0001 | daiyue | 确定体 | 不合格 | {"faithfulness": 2, "tense": 3, "owner": 2, "structure": 3} | number+requirement+org | 0.85 | fail | ['generic', 'acc_fail', 'untrace_num'] | 是 | 508 | 输出第五条“确保行政诉讼案件胜诉率持续保持在90%以上”中的90%在材料中无出处，材料仅有“除1件工伤认定案件败诉外，其余已判决26件区人民政府均胜诉”，属编造 |
| 12 | s3-real-0006 | daiyue | 确定体 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | none | 0.8 | pass | [] | 是 | 595 | 数字均可溯源：'2026年底建成5个社区、培育50家主体'与材料'争取2026年底，建成5个OPC社区，培育人工智能OPC主体50家'一致。 |
| 13 | s3-real-0011 | daiyue | 确定体 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | none | 0.78 | pass | [] | 是 | 329 | 开头“会议确定，原则同意《泰安市岱岳区农村饮用水水源地保护区划分方案》”与材料“建议《方案》经区政府常务会审议通过后”方向一致，未把待办写成已完成。 |
| 14 | s3-real-0016 | daiyue | 确定体 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | none | 0.82 | pass | [] | 是 | 351 | 输出开头写“会议要求，深入学习领会住建部、省、市城市防汛工作会议精神”，但任务单要求以“会议确定，原则同意…”起笔，开头体例与要求不符。 |

- 一致 8/14（口径：judge 合格↔E0 pass；judge 不合格↔E0 fail；judge 边界记为一致，需人工裁决）

