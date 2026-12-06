p='S3-GOLD-SPEC.md'
s=open(p,encoding='utf-8').read()
anchor='---\n\n## 3. 标注流程（每场 90–120 分钟）'
assert s.count(anchor)==1
add='''### 2.2 听证四件套的映射（H 轨，不用人工标注）

H 轨的输入输出都是官方件，标注工作只是**抽取 + 对齐**，不需要判断：

| 金标字段 | 取自 | 规则 |
|---|---|---|
| `meeting.attendees` | 参加人名单公告 / 报告"参加人员"节 | 主持人、听证员、陈述人、参加人、记录员分别 `role` |
| `meeting.transcript` | 听证笔录 | 逐字照录，保留"主持人：""陈述人：""参加人："轮次 |
| `decisions[].statement` | 报告"意见建议汇总" | 一条意见一条，保留原编号 |
| `decisions[].topic` | 报告意见条目的标题 | 8–20 字 |
| `decisions[].decision_type` | 报告"采纳情况" | 采纳=`adopt`；部分采纳=`partial_adopt`；不采纳=`reject`；未回应=`defer` |
| `decisions[].owner` | — | 统一 `[]`（听证无责任人） |
| `decisions[].deadline` | — | 统一 `null` |
| `decisions[].evidence` | 笔录对应段落 | 找不到对应段落时 `source="official_only"`，并标 `in_record=false` |

**`in_record` 必须标。** 报告里的意见可能来自书面意见或会前调研，笔录里没有。这类条目：

- 计入"官方条目总数"，用于算召回下界；
- 不计入"发言人归属"评分；
- 不因模型没写而判错（模型只看到笔录）。

报告末尾的"听证组结论"单独记一条 `decision`，`decision_type=note_only`，`statement` 用结论原文。

'''
s=s.replace(anchor, add+anchor)
open(p,'w',encoding='utf-8').write(s)
print('ok')
