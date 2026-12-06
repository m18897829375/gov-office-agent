# S3 合同对齐评测集 Schema（v1）

> 目的：让 S3 评测集能**直接喂给**项目合同 `meeting_title / meeting_time / attendees / transcript`
> 生效：2026-12-02　｜　由 lead 定义，采集方按此产出，不得自行改字段名

---

## 1. 每条样本的结构

```json
{
  "id": "s3a-0001",
  "scenario": "minutes",
  "sub_scenario": "发布会实录 | 会议开放 | 人大审议",
  "meeting_type": "press_conference | open_executive | npc_review",
  "difficulty": "easy | medium | hard",
  "input": {
    "meeting_title": "国家卫生健康委2026年11月24日新闻发布会",
    "meeting_time": "2026-11-24",
    "meeting_place": "四川省自贡市融媒体中心新闻发布厅",
    "host": "胡强强（国家卫生健康委新闻发言人）",
    "attendees": [
      {"name": "邓正权", "title": "四川省卫生健康委党组书记、主任"},
      {"name": "肖冰东", "title": "四川省自贡市委副书记、市人民政府代理市长"}
    ],
    "observers": [
      {"name": "王慧", "title": "列席公众代表"}
    ],
    "transcript": "【胡强强】各位媒体朋友……\n【邓正权】谢谢您的提问……"
  },
  "query": "把下列会议记录整理成会议纪要，输出结构化 JSON：topics / decisions / action_items。若本次会议未形成议定事项，decisions 与 action_items 必须为空数组，不得编造。",
  "expected": {
    "has_decisions": false,
    "decisions": [],
    "action_items": [],
    "gold_source": "none | official_minutes",
    "gold_note": "信息发布类会议，官方未发布议定事项"
  },
  "real_level": "L0",
  "provenance": {
    "source_type": "政府新闻发布会文字实录",
    "url": "https://...",
    "issuing_org": "国家卫生健康委",
    "published": "2026-11-25",
    "fetched_at": "2026-12-02",
    "transcript_basis": "verbatim | edited_digest"
  },
  "split": "dev | test"
}
```

---

## 2. 硬规则

| 项 | 规则 |
|---|---|
| `attendees` | **只放「出席」**；`observers` 放列席/旁听/公众代表，两者不得混 |
| `meeting_time` | `YYYY-MM-DD`；只有年月时写 `YYYY-MM`，并在 `provenance` 注明精度 |
| `transcript` | 正文逐字照录，保留「【发言人】」或「姓名：」标记；不得改写、不得摘要充当实录 |
| `has_decisions` | 会议**确实形成**议定事项才为 true；发布会/纯通报会为 false |
| `decisions` / `action_items` | 仅当官方发布了议定事项/纪要时填写，且**逐字取自官方文本**；否则空数组 |
| `action_items.owner` | 必须是 `attendees` 或官方文本点名的单位/人；`deadline` 缺失写 `"待定"` |
| `transcript_basis` | 逐字转写 = `verbatim`；经编辑的摘编 = `edited_digest`（必须如实标注） |
| 长度 | `transcript` 400–8000 字；过短（<300 字）不计入 |
| 来源 | 仅政府公开网站；每条落 URL，且实际 HTTP 200 打开过 |

---

## 3. 三路来源与目标量

| 子集 | 来源 | 目标 | 特点 | 决议 |
|---|---|---:|---|---|
| **s3a** | 国新办 / 部委 / 省市政府新闻办 发布会文字实录 | **30** | transcript 完整逐字、嘉宾名单齐全 | 无（`has_decisions=false`） |
| **s3b** | 县区「会议开放」栏目（公众代表列席常务会） | **30** | 出席+列席名单齐全、列席代表具名发言 | 有 |
| **s3c** | 省市人大常委会会议纪要/公报（HTML 优先） | **20** | 出席+列席+分组名单、审议意见具名 | 有（表决结果） |

合计 **80**，原 71 条另存为 `s3-eval-set-v2.jsonl`（材料→议定事项形态），不并入本合同集。

> **目标修订（2026-12-02）**：原定 120/60/40，按用户指示下调为 **30/30/20**。质量优先于数量，达不到就如实报数。

---

## 4. 验收（每路交付时自检并写进报告）

1. **字段完整率**：`meeting_title/time/attendees/transcript` 四项非空 ≥ 95%。
2. **名单可溯**：每个 `attendees[].name` 出现在页面正文中。
3. **transcript 可溯**：`transcript` 去空白后是页面正文的子串（编辑器插入的「【姓名】」标记除外，须在报告说明）。
4. **URL 200**：逐条实时校验。
5. **决议真值**：`has_decisions=true` 的样本，`decisions` 必须能在官方文本中逐字命中；`false` 的样本必须无「会议确定/原则同意」类表述。
6. **不得跨类混用**：`observers` 不得出现在 `attendees`。

---

## 5. 交付现状（2026-12-02）

| 子集 | 交付 | 合同可用 | transcript_basis | 处置 |
|---|---:|---:|---|---|
| s3a 发布会实录 | 采集中（目标 30） | — | `verbatim` | **唯一能做「逐字转写→纪要」的子集** |
| s3b 会议开放 | 17 | **11** | 列席发言原文 | 6 条 `attendees` 为空且 transcript <150 字，剔出主集，留作候选池 |
| s3c 人大审议 | 20 | 20 | **全部 `edited_digest`** | 只能做「审议摘编→纪要」弱监督对照，**不得声称逐字** |

**结论：真正符合「逐字会议记录 + 参会名单 → 生成纪要」的只有 s3a。**

s3b / s3c 的正确用途是「有真实决议的对照子集」，用于评测决议抽取与名单一致性，不用于评测长转写摘要。

### 5.1 s3a 的判分口径（无官方纪要金标）

发布会不产出会议纪要，因此 s3a 采用**规则判分**，不使用金标对照、不使用 LLM judge：

| 维度 | 判定方式 |
|---|---|
| 发言人归属 | 纪要中的观点能否归到 transcript 中真实出现的发言人 |
| 数字/机构可溯源 | 纪要中的数字、机构名能否在 transcript 中逐字找到 |
| 无编造 | 出现 transcript 中不存在的数字/单位/时限即扣分 |
| 无议定事项声明 | `has_decisions=false` 时必须声明，出现「会议决定/议定事项」即判负 |
| 结构完整 | 三段式（议题 / 内容 / 结论）是否齐全 |
