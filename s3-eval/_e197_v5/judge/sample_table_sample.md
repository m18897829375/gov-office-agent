# judge 抽检对照表（20%，人工核对用）

| # | id | origin | 体例 | judge overall | judge 轴分 | fabrication | conf | E0 严格判定 | E0 信号 | 一致? | 字数 | evidence 摘要 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | s3-cp-0001 | chiping | 议程体 | 边界 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 3} | none | 0.75 | pass | [] | 是 | 151 | 输出仅保留“剩余16个未整改图斑”等数字，均可溯源至材料“剩余未整改图斑共16个”，未出现材料外单位或时限。 |
| 2 | s3-dc-0001 | decheng | 叙事体 | 边界 | {"faithfulness": 4, "tense": 4, "owner": 3, "structure": 4} | none | 0.72 | pass | [] | 是 | 377 | 输出写“由区水利局牵头，区等重点部配合”，其中“区等重点部”表述残缺，且材料未载明配合单位，牵头与配合归属不清。 |
| 3 | s3-dc-0006 | decheng | 叙事体 | 不合格 | {"faithfulness": 2, "tense": 2, "owner": 2, "structure": 3} | conclusion+requirement+tense_flip | 0.85 | pass | [] | 否 | 470 | 材料为中共中央政治局会议新闻稿，并非“汇报”事项；输出首句“会议听取了中共中央政治局关于2月27日中共中央政治局会议精神的汇报”把材料未载明的汇报程序当成已发生 |
| 4 | s3-dc-0011 | decheng | 叙事体 | 边界 | {"faithfulness": 3, "tense": 4, "owner": 3, "structure": 3} | omission | 0.75 | fail | ['omission'] | 是 | 381 | 输出仅写“由区应急局牵头”，但材料中消防、道路交通、特种设备、烟花爆竹等分属不同领域，牵头单位被笼统归到区应急局，归属不准确。 |
| 5 | s3-dc-0016 | decheng | 叙事体 | 不合格 | {"faithfulness": 3, "tense": 4, "owner": 2, "structure": 3} | requirement | 0.82 | pass | [] | 否 | 262 | 材料为学习问答与法律解读，未载明任何单位、责任人或分工，输出亦未写牵头单位与责任人，与用户“写明牵头单位与责任人”的要求不符。 |
| 6 | s3-dc-0021 | decheng | 叙事体 | 不合格 | {"faithfulness": 3, "tense": 3, "owner": 3, "structure": 3} | tense_flip | 0.82 | pass | [] | 否 | 271 | 材料载明“率先开展‘信用容缺信封’改革，建成全市首个动态帮办机构”，属已完成事项；输出写成“加快‘信用容缺信封’改革，建成动态帮办机构”，把已完成事项改为待办， |
| 7 | s3-dc-0026 | decheng | 叙事体 | 不合格 | {"faithfulness": 2, "tense": 3, "owner": 3, "structure": 3} | requirement | 0.82 | pass | [] | 否 | 349 | 材料只写“请各位领导提出意见建议，以便继续完善、提升”，未载明“再论证可行性、数据支撑和实施路径”等会议要求，输出将其写成“经研究决定：一是由区政府办公室牵头… |
| 8 | s3-lx-0001 | lixia | 解读体 | 不合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 2} | none | 0.82 | pass | [] | 否 | 198 | 输出开头直接复述材料背景句“今年以来，全区上下认真贯彻落实…经济社会实现平稳健康发展”，未以“会议确定/会议指出”起笔，不符合会议纪要议定事项的体例。 |
| 9 | s3-lx-0006 | lixia | 解读体 | 不合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 2} | none | 0.82 | fail | ['transcribe'] | 是 | 282 | 输出开头直接复述材料背景“今年以来，全区上下按照"项目提升年"部署要求……经济社会实现平稳健康发展”，未以“会议确定/会议指出”起笔，不符合会议纪要议定事项的体 |
| 10 | s3-lx-0011 | lixia | 解读体 | 边界 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 3} | none | 0.78 | pass | [] | 是 | 220 | 开头直接以“该目录依据国家及山东省重大行政决策相关法规制度编制”起笔，未按会议纪要体例写“会议确定/会议原则同意”等结论句，缺少“会议结论”这一必备要素。 |
| 11 | s3-real-0001 | daiyue | 确定体 | 不合格 | {"faithfulness": 2, "tense": 3, "owner": 2, "structure": 3} | number+requirement+conclusion | 0.85 | fail | ['generic', 'acc_fail', 'untrace_num'] | 是 | 508 | 输出第五条“确保行政诉讼案件胜诉率持续保持在90%以上”中的90%在材料中无出处，材料仅有“除1件工伤认定案件败诉外，其余已判决26件区人民政府均胜诉”，属编造 |
| 12 | s3-real-0006 | daiyue | 确定体 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | none | 0.72 | pass | [] | 是 | 595 | 数字均可溯源：'2026年底建成5个社区、培育50家主体'与材料'建成5个OPC社区，培育人工智能OPC主体50家'一致。 |
| 13 | s3-real-0011 | daiyue | 确定体 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | none | 0.78 | pass | [] | 是 | 329 | “会议确定，原则同意《泰安市岱岳区农村饮用水水源地保护区划分方案》”与材料“建议《方案》经区政府常务会审议通过后”一致，结论有据。 |
| 14 | s3-real-0016 | daiyue | 确定体 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | none | 0.82 | pass | [] | 是 | 351 | 输出首句为“会议要求，深入学习领会……”，未按用户要求以“会议确定”起笔，属结构起笔偏差，但分条列明要求、未逐句全录，structure 仍达 4。 |

- 一致 9/14（口径：judge 合格↔E0 pass；judge 不合格↔E0 fail；judge 边界记为一致，需人工裁决）

