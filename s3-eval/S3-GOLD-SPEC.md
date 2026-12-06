# S3 会议纪要金标规范（Gold Spec v1）

> 日期：2026-12-02　｜　适用：S3 会议纪要　｜　配套：`S3-DATA-LANDSCAPE-2026-12-02.md`
> 目的：把"没有唯一标准答案"的纪要任务，拆成**唯一可判的事实**，让责任人/期限 ≥0.95 可复算。
> 执行方：标注员、复核人、评测工程师。字段名不得自行更改。

---

## 1. 核心原则

1. **只标事实，不标文风。** 决议、待办、责任、期限进主分；结构、措辞、篇幅进 rubric，不进主分。
2. **每条事实必须有证据区间。** 没有区间的事实一律不收——这是"防编造"的唯一硬约束。
3. **区分"会上说了"和"会上定了"。** 发言是讨论，定调才是决议；一把手最后定调优先。
4. **宁缺毋滥。** 拿不准的标 `defer` 或进 `disputed`，不硬凑。
5. **金标冻结后只增不改。** 修订走版本号，旧版本留档，保证历史报告可复算。

---

## 2. 数据结构

```json
{
  "id": "g-0001",
  "meeting": {
    "title": "XX区政府第XX次常务会议",
    "time": "2026-06-18",
    "place": "区政府三楼会议室",
    "type": "executive | special | party_group | office | hearing | npc_inquiry | press_conference",
    "host": {"name": "张三", "title": "区长"},
    "attendees": [
      {"name": "张三", "title": "区长", "role": "出席"},
      {"name": "李四", "title": "副区长", "role": "出席"},
      {"name": "王五", "title": "区医保局局长", "role": "列席"}
    ],
    "transcript": "……",
    "transcript_basis": "verbatim | near_verbatim | asr_corrected | edited_digest",
    "transcript_len": 6432
  },
  "gold": {
    "has_decisions": true,
    "decisions": [
      {
        "id": "D1",
        "topic": "医保基金专项整治",
        "statement": "原则同意开展专项整治，由区医保局牵头",
        "decision_type": "adopt",
        "owner": ["区医保局"],
        "deadline": null,
        "evidence": [{"start": 412, "end": 468, "quote": "区医保局要充分发挥牵头抓总的作用"}],
        "source": "official",
        "confidence": "high"
      }
    ],
    "action_items": [
      {
        "id": "A1",
        "task": "制定专项整治细化方案",
        "owner": ["区医保局"],
        "deadline": "2026-06-30",
        "deadline_raw": "6月底前",
        "evidence": [{"start": 500, "end": 540, "quote": "6月底前把方案报上来"}],
        "source": "annotated",
        "confidence": "high"
      }
    ],
    "non_decisions": [
      {
        "topic": "办公用房调整",
        "reason": "只听取汇报，未形成意见",
        "evidence": [{"start": 900, "end": 960, "quote": "这个先放一放，下次再议"}]
      }
    ]
  },
  "reference_minutes": "……人写的纪要全文，仅用于文风 rubric……",
  "meta": {
    "annotator": "A",
    "second_annotator": "B",
    "adjudicated": true,
    "adjudication_log": ["D2 是否算决议：仲裁认定为 non_decision"],
    "spec_version": "1.0",
    "created_at": "2026-12-02"
  }
}
```

### 2.1 字段规则

| 字段 | 规则 |
|---|---|
| `meeting.attendees` | **只放"出席"**；列席/旁听用 `role` 区分，不得混入出席 |
| `meeting.transcript` | 逐字或 ASR 校正稿，保留"姓名：""【姓名】"标记；不改写 |
| `transcript_basis` | 逐字=`verbatim`；人工整理=`near_verbatim`；ASR 校正=`asr_corrected`；摘编=`edited_digest` |
| `decisions[].topic` | 8–20 字，能唯一指认议题；同一议题多条决议加序号 |
| `decisions[].statement` | **一句话**，动宾结构，不含理由、不含过程 |
| `decision_type` | `adopt` 同意/通过；`partial_adopt` 部分采纳；`reject` 不同意；`defer` 暂缓/继续研究；`note_only` 仅传达学习 |
| `owner` | 规范单位名或人名；口头代称必须映射到名单；无法映射写 `[]` 并在 `confidence` 标 `low` |
| `deadline` | `YYYY-MM-DD`；相对期限能解析就解析，不能解析写 `null`，原文进 `deadline_raw` |
| `evidence` | `start/end` 为**原文** transcript 的字符偏移；`quote` 必须与区间内容逐字一致（程序校验） |
| `source` | `official` 来自官方纪要/议定事项；`annotated` 标注员从转写补 |
| `non_decisions` | 明确"没定"的议题，**必须单列**——这是测"不硬编决议"的负样本 |

### 2.2 听证四件套的映射（H 轨，不用人工标注）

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

---

## 3. 标注流程（每场 90–120 分钟）

### 第 1 步：切议题（15 分钟）

- 有官方纪要：按纪要小标题切；
- 无官方纪要：按"汇报人切换 / 话题跳转 / 主持人小结"切；
- 每段记 `start/end`，形成 `topics[]`。

### 第 2 步：判"定没定"（20 分钟）

对每个议题问三个问题：

1. 主持人有没有给出明确结论？（"同意""原则同意""通过""就这么办"）
2. 有没有推翻前面的讨论？（"刚才说的不算""还是按原来的"）
3. 有没有明确"下次再议""先放一放"？

三问都否 → `non_decisions`；有一是 → `decisions`。

### 第 3 步：抽决议（20 分钟）

- 一条决议只写**结论**，不写理由；
- 理由、背景、依据放 `reference_minutes`，不进 `statement`；
- 同一议题的"同意 + 要求"拆成 1 条 decision + N 条 action_item。

### 第 4 步：抽待办（30 分钟）

每条待办必须能回答：**谁、做什么、什么时候**。

| 情况 | 处理 |
|---|---|
| 明确单位 + 明确时间 | 正常填 |
| 明确单位 + 相对时间 | 能解析就解析（"6月底前"→ 当年 6-30），否则 `deadline=null` + `deadline_raw` |
| 口头代称（"老张他们"） | 查名单映射；映射不到写 `owner=[]`，`confidence=low` |
| 多人/多单位 | `owner` 全部列出，顺序按原文 |
| 只有"各级各部门" | `owner=["各级各相关部门"]`，算弱责任，评测时单列 |

### 第 5 步：标证据（15 分钟）

- 每条 decision/action 至少 1 个区间；
- 区间要包含**判定依据的原话**，不是标题；
- 区间不重叠超过 50%。

### 第 6 步：双标 + 仲裁（第二人 90 分钟 + 仲裁 30 分钟）

- 第二人**独立**标，不看第一人结果；
- 差异逐条过：是"漏"还是"判得不一样"；
- 判得不一样 → 记入 `adjudication_log`，按规范裁决；规范没覆盖的 → 补规范，版本 +0.1。

---

## 4. 难例处理（必须覆盖）

| # | 难例 | 正确标法 | 错误标法 |
|---|---|---|---|
| 1 | "这个事就这么定，老张你们牵头，月底前拿方案" | decision(adopt, owner=老张映射, deadline=月底) | 只标 decision 不标 action |
| 2 | "原则上同意，但具体条款再抠一下" | `partial_adopt` + action(修改条款) | `adopt` |
| 3 | 前面说"我同意"，最后区长说"这个再研究" | `defer`，前面的同意不算 | 标 `adopt` |
| 4 | "让政府办那边跟一下" | owner 映射到政府办；映射不到 `[]` + low | 编一个具体人名 |
| 5 | "等省里文件下来再说" | `defer`，deadline=null，raw 记原话 | 编一个日期 |
| 6 | 只传达上级文件，无本单位决定 | `note_only`，无 action | 硬写"会议要求…" |
| 7 | 列席单位发言提了建议，未被采纳 | 不进 decisions；可进 `non_decisions` | 当决议 |
| 8 | 涉密段落被剪掉，转写有跳段 | 按现有文本标，不补 | 用常识补全 |
| 9 | 同一议题有多轮定调 | 以最后一次为准，前次进 `adjudication_log` | 两条都标 |
| 10 | 出席名单有 8 人，转写只出现 5 人发言 | 名单照录 8 人，不因未发言删 | 只留发言的 5 人 |

---

## 5. 文本规范化（评分前统一执行）

程序在做匹配前，对 gold 和预测**同时**执行：

1. 全角转半角（保留中文标点语义）；
2. 去空白、去 `【】`、去 `（）` 内的补充说明（仅用于匹配，不改原文）；
3. 中文数字转阿拉伯数字（"六月底"→"6月底"，"三千万"→"3000万"）；
4. 日期统一 `YYYY-MM-DD`；"月底/月初/旬"按会议日期所在月解析；
5. 单位简称归一（`区医保局` = `医保局` = `区医疗保障局`），用 `aliases.json` 维护；
6. 人名去职务前缀（"区医保局李传明同志"→"李传明"）。

规范化只用于**匹配**，报告里展示仍用原文。

---

## 6. 评分算法

### 6.1 决议匹配

对预测的每条 decision，在 gold 里找最佳匹配：

```
match = topic_sim >= 0.45 AND decision_type == gold.decision_type
```

`topic_sim` 用字符二元组 Jaccard；gold 可带 `aliases` 提升召回。

- TP：匹配上且 type 一致；
- FP：匹配不上，或 type 不一致；
- FN：gold 未被匹配。

报 `P / R / F1`。**type 不一致算 FP + FN 各一次**（不静默降级）。

### 6.2 待办匹配

```
match = task_sim >= 0.45          # 只看任务，不看责任人
```

**关键：`owner` 不能进匹配条件。** 否则"任务对了但责任人写错"会被判成"没这个待办"，责任人准确率就只在已经对的样本上统计，系统性高估——0.95 会变得很容易。正确做法是先按 task 配对，再在配上的样本里单独算 owner / deadline。

- `owner_overlap`：规范化后集合交集 / gold 集合大小；完全一致才算对；
- 责任人准确率 = 任务已配对的 action 中 owner 完全一致的占比；
- 期限准确率 = `deadline` 解析后误差 ≤3 天；`null` 对 `null` 算对；`null` 对具体日期算错。

### 6.3 编造判定（gate）

预测的每条 decision/action，若同时满足：

1. 在 gold 中无匹配；且
2. `evidence.quote` 规范化后在 transcript 中找不到（子串不命中）；

→ 计 `unsupported`。**unsupported > 0 即 gate 失败**，不论其他分多高。

### 6.4 名单一致性

预测里出现的所有人名，必须 ⊆ `attendees[].name` ∪ transcript 中出现的人名。多一个即失败。

### 6.5 输出

```json
{
  "n": 30,
  "decisions": {"p": 0.91, "r": 0.88, "f1": 0.89},
  "action_items": {"p": 0.86, "r": 0.83, "f1": 0.84},
  "owner_acc": 0.96,
  "deadline_acc": 0.95,
  "unsupported": 0,
  "attendance_ok": 30,
  "by_difficulty": {"easy": {}, "medium": {}, "hard": {}},
  "gate": "pass"
}
```

**分轨报**：G 轨报准确率；R/M 轨只报覆盖率与不编造，**不得把覆盖率写成准确率**。

---

## 7. 验收映射

| 合同指标 | 用哪个轨 | 口径 |
|---|---|---|
| 责任人 ≥0.95 | **仅 G 轨** | `owner_acc`，30 场 |
| 期限 ≥0.95 | **仅 G 轨** | `deadline_acc`，30 场 |
| 决议辅助、不自动分发 | G 轨 | 决议 F1 只做参考，不设硬线 |
| 0 编造 | 全轨 | `unsupported == 0` |

---

## 8. 交付物清单（每批）

| 文件 | 内容 |
|---|---|
| `gold-v1.jsonl` | 全量金标，一条一场 |
| `aliases.json` | 单位/人名/日期别名表 |
| `adjudication-log.md` | 争议条目与裁决理由 |
| `iaa.json` | κ、一致率、争议率 |
| `README.md` | 抽样框、脱敏说明、授权编号、版本 |

---

## 9. 版本

| 版本 | 日期 | 变更 |
|---|---|---|
| 1.0 | 2026-12-02 | 首版；定义事实级金标、证据区间、四类决议、难例十条 |
