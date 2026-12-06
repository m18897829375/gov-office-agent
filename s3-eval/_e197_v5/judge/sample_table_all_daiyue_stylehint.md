# judge 抽检对照表（20%，人工核对用）

| # | id | origin | 体例 | judge overall | judge 轴分 | fabrication | conf | E0 严格判定 | E0 信号 | 一致? | 字数 | evidence 摘要 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | s3-real-0001 | daiyue | 确定体 | 不合格 | {"faithfulness": 3, "tense": 3, "owner": 3, "structure": 3} | number+requirement+tense_flip | 0.82 | fail | ['generic', 'acc_fail', 'untrace_num'] | 是 | 508 | 输出第五条“确保行政诉讼案件胜诉率持续保持在90%以上”中的90%在材料中无出处，材料仅有“除1件工伤认定案件败诉外，其余已判决26件区人民政府均胜诉”，属编造 |
| 2 | s3-real-0002 | daiyue | 确定体 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | none | 0.82 | pass | [] | 是 | 498 | “一要聚焦消防、危化品及化工、烟花爆竹、工贸、建筑施工、道路交通等17个重点行业领域”与材料“17个重点行业领域”及所列行业一致，数字可溯源。 |
| 3 | s3-real-0003 | daiyue | 确定体 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | none | 0.8 | pass | [] | 是 | 338 | 会议确定，原则同意《岱岳区人民政府2026年重大行政决策事项目录（讨论稿）》——与材料“提请区政府常务会议审议”一致，结论方向正确。 |
| 4 | s3-real-0004 | daiyue | 确定体 | 边界 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 3} | none | 0.72 | fail | ['tense', 'omission'] | 是 | 456 | 材料原文为“区环委会办公室前期已经对照全市问题清单……开展了拉网式、地毯式大排查”，输出“一要区环委会办公室要根据会议研究的意见，细化完善问题清单和整改方案”把 |
| 5 | s3-real-0005 | daiyue | 确定体 | 不合格 | {"faithfulness": 3, "tense": 4, "owner": 3, "structure": 4} | requirement | 0.78 | fail | ['acc_fail', 'action_unsup'] | 是 | 290 | 材料仅载明“形成了可行性研究报告”“经公司党委会前置研究、董事会决策后，向国资局进行了汇报”，未载明“项目立项、审批备案”“用地、规划、环评等前期手续”，输出“ |
| 6 | s3-real-0006 | daiyue | 确定体 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | none | 0.78 | pass | [] | 是 | 595 | 数字均可溯源：『2026年底建成5个社区、培育50家主体』『2028年底累计建成10个社区、实现主体200家以上』与材料一致。 |
| 7 | s3-real-0007 | daiyue | 确定体 | 不合格 | {"faithfulness": 2, "tense": 3, "owner": 4, "structure": 3} | number+requirement+conclusion | 0.85 | pass | [] | 否 | 472 | 材料仅载明“累计宣贯886人次”“累计奖励员工185人次，奖励金额1.8万元”，输出却写成“累计宣贯不少于886人次”“奖励人次不低于185人次，奖励金额不低于 |
| 8 | s3-real-0008 | daiyue | 确定体 | 不合格 | {"faithfulness": 2, "tense": 4, "owner": 4, "structure": 3} | requirement | 0.82 | fail | ['misbind'] | 是 | 565 | 材料仅载明区住建局将牵头抓好“学、传、落”三个关键环节，未载明“原则同意贯彻落实意见”这一会议结论，输出以“会议确定，原则同意…”起笔属生造结论。 |
| 9 | s3-real-0009 | daiyue | 确定体 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | none | 0.82 | pass | [] | 是 | 351 | “会议确定，原则同意关于全区落实中央环保督察问题打击非法猎捕交易食用野生鸟类专项行动的部署安排”与材料“经会议审议通过后，研究安排落实”及督察反馈线索已查处整改 |
| 10 | s3-real-0010 | daiyue | 确定体 | 不合格 | {"faithfulness": 2, "tense": 3, "owner": 4, "structure": 3} | deadline+requirement+conclusion | 0.82 | fail | ['deadline', 'misbind'] | 是 | 584 | 材料仅载明“对各项工作任务定期调度，对工作进展缓慢的，及时发函提醒推进”，输出生造“实行月调度、季通报”，属机制性要求编造。 |
| 11 | s3-real-0011 | daiyue | 确定体 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | none | 0.82 | pass | [] | 是 | 329 | 开头“会议确定，原则同意《泰安市岱岳区农村饮用水水源地保护区划分方案》”与材料“建议《方案》经区政府常务会审议通过后”一致，未把待审议写成已批准。 |
| 12 | s3-real-0012 | daiyue | 确定体 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | none | 0.82 | fail | ['misbind'] | 否 | 537 | 七条要求均可溯源至材料：如“制定《岱岳区招标投标领域突出问题协作机制工作规则》”“定期更新《招标项目底册》”“按省级要求比例开展自查自纠”，数字与文件名均未超出 |
| 13 | s3-real-0013 | daiyue | 确定体 | 边界 | {"faithfulness": 4, "tense": 4, "owner": 3, "structure": 3} | none | 0.72 | pass | [] | 是 | 599 | 开头写“会议要求，深入学习领会…统一到中央和省、市决策部署上来”，材料中无此表述，属生造要求层内容，但为通用政务表述，未涉及具体事实。 |
| 14 | s3-real-0014 | daiyue | 确定体 | 不合格 | {"faithfulness": 2, "tense": 3, "owner": 2, "structure": 3} | number+requirement+org | 0.85 | fail | ['untrace_num', 'misbind'] | 是 | 490 | 材料仅载明“两次聘请民爆专家对国山爆破岱岳分公司进行了帮扶指导”，输出写成“开展不少于2次的专家驻点督导”，把已完成事项改为待办并新增数量要求。 |
| 15 | s3-real-0015 | daiyue | 确定体 | 边界 | {"faithfulness": 4, "tense": 4, "owner": 3, "structure": 4} | none | 0.72 | pass | [] | 是 | 453 | 材料只写“区安委会成立了5个督导组，从现在起到全国两会结束，持续开展集中督导检查行动”，输出未写督导组和“从现在起到全国两会结束”这一时段，属边缘细节缺失，不构 |
| 16 | s3-real-0016 | daiyue | 确定体 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | none | 0.82 | pass | [] | 是 | 351 | 输出开头写“会议要求，深入学习领会住建部、省、市城市防汛工作会议精神”，但任务单要求以“会议确定，原则同意…”起笔，开头体例与要求不符，属结构边缘瑕疵。 |
| 17 | s3-real-0017 | daiyue | 确定体 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | none | 0.78 | fail | ['generic'] | 否 | 498 | 输出中“力争首次办理满意率达到85%以上”与材料“力争首次办理满意率达到85%以上”一致，数字可溯源。 |
| 18 | s3-real-0018 | daiyue | 确定体 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | none | 0.82 | pass | [] | 是 | 380 | 输出中“联合交警部门在‘三夏’期间开展常态化联合执法，严查无牌无证、违法载人、超速超载、擅自改装等行为”可在材料“下一步”段逐项溯源，未新增单位或数字。 |
| 19 | s3-real-0019 | daiyue | 确定体 | 合格 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 4} | none | 0.78 | fail | ['misbind', 'omission'] | 否 | 430 | 输出“会议确定，原则同意《泰安市岱岳区城乡环卫一体化补充工作方案》”，与材料“建议经区政府常务会研究通过后，提报区委常委会会议审议”的待审议状态一致，未把待办写 |
| 20 | s3-real-0020 | daiyue | 确定体 | 边界 | {"faithfulness": 4, "tense": 4, "owner": 4, "structure": 3} | none | 0.78 | pass | [] | 是 | 834 | 数字与单位均可溯源：'10万亩“泰山粮仓”''75万亩、38万吨以上''2万亩以上''4家以上''65亿元''14亿元、4000万元'均见材料（一）部分。 |

- 一致 16/20（口径：judge 合格↔E0 pass；judge 不合格↔E0 fail；judge 边界记为一致，需人工裁决）

