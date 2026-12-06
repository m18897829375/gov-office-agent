# WP6 / E197 报告：S3 v5 runner（体例自适应）+ 三条断言

> 工作目录 `C:\Users\ASUS\Desktop\agent开发项目\s3-eval`（非 git）。
> 设计依据：`STYLE-ADAPT-DESIGN.md`（E190）、`STYLE-IMPACT-MATRIX.md`。
> 决策记录：`STYLE-DECISIONS.md`。
> 只读约束：`run_agent_eval_v4.py`、`score_agent_eval_v5.py`、`style_probe.py`、`style-labels.jsonl`、
> `s3-eval-set-v2.jsonl`、`s3-regression-set.jsonl`、`eval-audit.json` 全部未改（见 §1 / §3.5 的 mtimes 断言）。

---

## 0. 一句话

体例自适应的**离线部分全部完成并有脚本断言**：岱岳 20 条装配**逐字节一致 20/20**、
非岱岳 51 条**首句族 51/51**、非岱岳 **not_stated 括注 46→0**、篇幅带机制**全项注入**；
判分用 v5 评分器**双口径**复算（岱岳 严格 65.0% / 宽松 85.0%）。

**live（rev-C 正式，19:57–20:07，71/71）**：A1 装配 **PASS 20/20**、A2 **PASS 51/51 + 括注 0/51**、
**A3 PASS**（确定 95% / 叙事 97% / 解读 100% / **议程 4/4=100%**，cp-0004 254→146 字）、
probe/mtime **PASS**；但 **A1 判分 FAIL**（judge 岱岳 **45.0%** < 73.3%；E0 严格 55.0%、宽松 85.0%）、
**回归 25/27 FAIL**（dc-0030/dc-0032 裸 <tool_call> 格式抖动，已定性、最终交付正常）。
rev-B 为上一轮（A 修复前，议程 3/4、回归 27/27）；rev-A 因污染窗口作废。
judge 抽检一致率 64.3%（宽松）< 80% → **judge 数据只作参考、不采信**（E189 12A.2）。
详见 §7.13（最终验收）/ §7.8–7.10 / §7.12。

## 1. 断言表

| # | 断言 | 判据 | 离线结果 | live 结果 |
|---|---|---|---|---|
| A1 | 岱岳 20 条与 v4 逐字节一致 | 20/20 | **PASS 20/20**（双通道：重装配 vs 存量成稿 = 20/20；v4.assemble_minutes vs v5.assemble 同对象 = 20/20） | rev-A 作废；rev-B PASS；**rev-C PASS 20/20（最终）** |
| A1s | 岱岳判分 | **judge 合格率 ≥73.3%**（历史口径）；E0 严格/宽松并列 | **PASS**（E0）：宽松 17/20=85.0%、严格 13/20=65.0% | **rev-C FAIL**：judge **45.0%（9/5/6）< 73.3%**；E0 严格 11/20=55.0%、宽松 17/20=85.0%（rev-B：judge 40.0%、E0 55/90） |
| A2 | 非岱岳 51 条首句族命中 | ≥46/51 | **PASS 51/51** | rev-A 作废；rev-B PASS；**rev-C PASS 51/51（最终）** |
| A2b | 非岱岳 not_stated 括注 | =0 | **PASS 0/51**（v4 为 46/51） | rev-A 作废；rev-B PASS；**rev-C PASS 0/51（最终）** |
| A3 | 各体例篇幅落带 | ≥80%/体例 | **机制 PASS**（带值 5/5、prompt 注入 5/5、金标实测带复算 5/5、lint 按体例判长 2/2） | **rev-C PASS**：确定 95% / 叙事 97% / 解读 100% / **议程 4/4=100%**（rev-B 为议程 3/4） |
| A1j | judge（E3.1） | 岱岳切片为 A1 判分历史口径 | 未跑（离线） | **rev-C：岱岳 v2 45.0%、hint 50.0%；全量 v2 21.1%；解读体两轮均 0/15；抽检一致率 64.3%（宽松）/35.7%（严格）< 80% → 不采信**（§7.13.4–7.13.5） |
| — | `style_probe.py check` | exit 0 / OK | **PASS OK** | rev-A OK；**rev-B OK** |
| — | 受保护文件 mtime/md5 | 未变 | **PASS**（7 文件；含 E192 pre 快照历史比对 0 不符） | rev-A PASS；**rev-B PASS** |
| — | 回归集 27 条断言 | 27/27 | N/A（离线干跑 27/27，非 v5 真产物） | **rev-C 25/27（新口径）/ 24/27（旧口径）**：dc-0030/0032 裸 <tool_call> 格式抖动（非 rev-C 改动引入，§7.13.3）；旧口径另有 dc-0024（owners 文本=15）。rev-B 为 27/27 · 26/27 |

---

## 2. 交付物

| 文件 | 说明 |
|---|---|
| `run_agent_eval_v5.py` | v5 运行器（从 v4 复制后改 6 处体例层；内容层机制原样） |
| `assert_v5.py` | 三条断言脚本（`--offline` / `--live` / `--all`，exit 0/1） |
| `STYLE-DECISIONS.md` | 决策记录：5 体例画像、6 处改点映射、岱岳 7 条保留逐条理由、历下拍板、口径披露 |
| `WP6-REPORT.md` | 本报告 |
| `_e197_v5/offline/assemble_compare.jsonl` | 71 条逐条离线装配比对（含结构化字段、两次比对结果、字数/族/括注） |
| `_e197_v5/offline/offline_report.md` | 同上，markdown 表 |
| `_e197_v5/offline/offline_summary.json` | 离线断言机读汇总 |
| `_e197_v5/assert/assert_offline.txt` | 离线断言日志（本次运行完整 stdout） |
| `_e197_v5/assert/protected_baseline.json` / `protected_check.json` | 受保护文件基线 + 比对 |
| `_e197_v5/assert/style_probe_check.txt` | 判定器未被污染的复跑输出 |
| `_e197_v5/score/strict_loose.md` | 双口径判分表（live 后产出；离线已在断言日志内并列） |
| `_e197_v5/live/` | 轮询日志（rev-A 窗口）、live 断言 stdout（rev-A 标 VOID） |
| `_e197_v5/live-revB/` | **rev-B 正式 live 产物**（71 条 output.md/structured.json/meta.json + run.log） |
| `_e197_v5/REVB-FIXES.md` | rev-B 两处改动 + 附带 3 个装配缺陷的 diff、依据、前后对照 |
| `_e197_v5/judge/` | judge 双口径：`judge_all*.jsonl`、`judge_sample*.jsonl`、`judge_table_all.md`、`judge_table_sample.md`、cost json |
| `_e197_v5/_e2e_fake/` | 假引擎全 71 条端到端链路测试产物（非 live 证据） |
| `_e197_v5/_revb_preview/` | rev-B 重放（live 已提交对象 + 新装配） |
| `_e197_v5/poll_and_run.py` | 轮询 + 自动跑 live 流水线（30 s × 60 min） |
| `_e197_v5/_build_synthetic_runs.py` | 合成产物构造器（干跑 live 代码路径，不是 live 证据） |

---

## 3. 离线方法（为什么这些结论可信）

### 3.1 A1 的两条独立通道

1. **不动点通道**：把 v4 存量 `runs/agent-s3-v4/<id>/output.md` 用反向解析器还原成结构化四字段
   （decision / owners / actions / not_stated），再喂给 `v5.assemble(style=确定体, kind)`，
   与**同一份** v4 存量成稿做**字节比较**。这条通道证明「v5 拼装对岱岳存量输出的复现是恒等的」。
2. **函数级通道**：同一结构化对象分别喂 `v4.assemble_minutes()` 与 `v5.assemble()`，比两者输出。
   这条通道不依赖解析器的正确性，直接证明两代拼装函数在确定体分支上等价。

反向解析器在 71 条上**全部完整解析**（71/71，尾部残留 0），因此 A1 的 20 条不是「挑出来的」。
两条通道均 20/20。

### 3.2 判分口径

- 用 `score_agent_eval_v5.py` 的**函数**（`score_one_v5` / `verdict_of` / `classify_run` /
  `calibers`）对任意 runs 目录重算，**不修改评分器、不写 `_v5_e192/`**。
  字段装配与 `cmd_score` 逐项对齐（含 `extra_of` / `required_elements` / `effective_run_class`）。
- 严格 = 15 项 `STRICT_SIGNALS` 任一命中；宽松 = 4 项 `LOOSE_SIGNALS` 任一命中；
  每口径再分「含/剔除 degraded」，**四列并列**（不挑有利口径）。

### 3.3 体例判定未重写、未泄漏

- v5 只 `from style_probe import infer_style`：与 `labels`/`predict` 是**同一份代码**。
- 判定输入只有 `title + text`，不使用 `origin`/`provenance`/`gold_answer`。
- 分布复算：确定体 20 / 领学体 0 / 叙事体 32 / 解读体 15 / 议程体 4，unknown 0，
  与 E190 设计一致（岱岳 20 条全部 R3 → 确定体；领学体 0 条是设计已知上限）。

### 3.4 live 代码路径已干跑

`_e197_v5/_build_synthetic_runs.py` 用离线重装配结果伪造一套 71 条产物（`structured.json` +
`meta.json`），跑 `assert_v5.py --live --runs _e197_v5/_selftest_runs`：
A1 装配层 20/20、A2 51/51、回归 27/27、probe/mtimes PASS，说明 live 分支实现可用。
**该干跑不是 live 证据**，只用于在引擎未就绪时排除「代码写错」这一类失败。

另有两个不依赖引擎的回路测试：
- `_e197_v5/_test_runner_loop.py`：假引擎驱动 `run_item` 走完 read_material → check_draft →
  submit_minutes，覆盖 4 类体例 + 2 条反向用例（首句写错被 lint 指出、拼装层强制校正）。
- `_e197_v5/_check_content_layer.py`：见 §3.5。

### 3.5 内容层「零改动」的机器证明

`python _e197_v5/_check_content_layer.py` 用 AST 比较（剥掉 docstring/注释）v4 与 v5 的
**17 个内容层函数体**与 **8 个内容层常量**：

```
内容层函数 AST 相同：17/17
内容层常量相同：8/8
结论：PASS（内容层零改动）
```

覆盖：`cn_idx`、`build_whitelist`、`whitelist_text`、`normalize_not_stated`、
`validate_structured`、`actions_deadline_hits`、`owner_sort_key_fn`、`parse_structured`、
`ghost_orgs_in`、`owner_case_mentions`、`recover_tool_call`、`salvage_text`、
`load_kind_map`、`resolve_kind`、`extract_persons`、`flat`、`whitelist_size`。
常量：`NS_DIMS`/`NS_LITERAL`/`NS_PARSE_RULES`/`CHECK_LIMIT`/`GATE_ERR`/`SCHEMA_ERR`/
`DEDUP_WARN`/`GHOST_ERR`。

> 唯一预期差异是 `SUBMIT_SCHEMA` 里两个字段的**描述文案**（decision 改「由体例决定」、
> check_draft 改「体例首句/字数带」），字段结构与 required 未变。

### 3.6 受保护文件断言

- 首次运行写 `_e197_v5/assert/protected_baseline.json`（7 个文件 mtime/size/md5），
  之后每次运行比对；
- 额外断言 **每个受保护文件 mtime 早于本会话开始时刻**（2026-11-30T18:36:34+08:00），
  即本会话内没有任何一次改动；
- 独立历史比对：`_v5_e192/mtimes_pre.json`（E192 在本次会话之前拍的快照）里登记过的
  `s3-eval-set-v2.jsonl`、`s3-regression-set.jsonl` md5 与当前完全一致（0 处不符）。

---

## 4. 关键数字

### 4.1 体例判定与 opening 来源

| 项 | 值 |
|---|---|
| 判定分布（71） | 确定体 20 / 领学体 0 / 叙事体 32 / 解读体 15 / 议程体 4 |
| unknown / 降级 | 0 |
| opening 来源（离线重装配） | 模型首句保留 `model` 20（全部岱岳确定体）／模板 `template` 36／材料首句 `material` 15（全部解读体） |

### 4.2 A1：岱岳 20 条

| 项 | 值 |
|---|---|
| 反向解析完整 | 20/20 |
| 重装配 == v4 存量成稿（字节） | **20/20** |
| v5.assemble == v4.assemble_minutes（同对象） | **20/20** |
| 判分（严格/宽松） | 13/20 = **65.0%** ／ 17/20 = **85.0%** |
| 判分 全量 71 条（对照） | 严格 47/71 = 66.2% ／ 宽松 68/71 = 95.8% |

### 4.3 A2：首句族与声明

| 项 | v4 现状 | v5 离线 |
|---|---|---|
| 非岱岳 51 条首句族 = 金标族 | 0/51（decheng 0/32、lixia 0/15、chiping 0/4） | **51/51** |
| 非岱岳带 not_stated 括注 | 46/51 条 | **0/51 条** |
| 全量带括注 | 64/71 条 | 18/71 条（全部岱岳，阶段一 keep） |

### 4.4 A3：篇幅（离线投影，非 live 判据）

| 体例 | n | v4 成稿落带（实测带） | v5 离线重装配（实测带） | v5 离线重装配（prompt 带） |
|---|---|---|---|---|
| 确定体 | 20 | 19/20 = 95% | 19/20 = 95% | 16/20 = 80% |
| 叙事体 | 32 | 31/32 = 97% | 31/32 = 97% | 26/32 = 81% |
| 解读体 | 15 | 9/15 = 60% | **12/15 = 80%** | 11/15 = 73% |
| 议程体 | 4 | 0/4 = 0% | 0/4 = 0% | 0/4 = 0% |

**读法**：离线重装配**不改正文**（正文仍是 v4 的结构化 actions），所以议程体必然不可能落带
（金标 120–203 字，v4 成稿 308–434 字）；解读体靠首句变短 + 去括注从 9/15 提到 12/15。
**live 才能验证模型是否按字数带压缩正文**；prompt 已为此收紧（议程体 1–2 条/≤50 字、
解读体 2–3 条/≤60 字），但这仍是 A3 的最大风险点（见 §6 风险 1）。

### 4.5 判分双口径（全量 71，离线基线）

| 口径 | 通过/总数 | 通过率 |
|---|---|---|
| 严格·含 degraded | 47/71 | 66.2% |
| 严格·剔除 degraded | 47/50 | 94.0% |
| 宽松·含 degraded | 68/71 | 95.8% |
| 宽松·剔除 degraded | 47/50 | 94.0% |

> 「严格·剔除 degraded 94%」不能当成真实水平：degraded 的定义里就包含「判定=borderline」，
> 剔除后剩下的行按构造必然严格合格（同 `SCORER-V5-REPORT.md` 的告诫）。

### 4.6 合成干跑的判分信号（供 live 前预警，不是结论）

在合成产物上，严格 50/71（比 v4 基线 +3）、宽松 66/71（−2）。翻转 7 条：
- fail→pass 5 条（cp-0001/cp-0003/dc-0024/lx-0008 的 `tense` 消失；cp 两条因首句不再是「会议确定」）
- pass→fail 2 条（lx-0003/lx-0014 的 `acc_fail`）——**合成产物里 v4 的「owners 牵引行」在解读体不渲染，
  单位名随之中断**；live 已用 prompt 要求「正文陈述句点名主责单位」缓解，需在 live 里重点看这 2 条。

---

## 5. 与 E190 设计的对应（是否漏改/多改）

6 处删/改点全部落地，逐条映射与验收证据见 `STYLE-DECISIONS.md` §2。要点：

- `DECISION_LEAD` → `STYLE_PROFILE` + `STYLE_OPENING_LITERAL`（确定体两字面原样）
- `SYSTEM` → `SYSTEM_BASE` + `STYLE_BRIEF`×5；v4:117 首句规定删除；v4:118 全局篇幅带换成体例带
- `force_decision_lead` → `fill_opening`（确定体同算法；其余体例不再整句替换）
- `assemble_minutes` → `assemble`（槽位化 + layout + declaration_policy）
- lint 篇幅/结论句/一致性提示全部按体例改写；traj 事件 `decision_lead_replaced` → `opening_filled{style,kind,rule}`
- 内容层（实体锁 / not_stated 枚举 / owners≤3 / 排序 / 120 字 / 数字人名时限核对 / cn_idx）**0 改动**

---

## 6. 风险与未完成项（rev-C live 后更新）

| # | 问题 | 证据（rev-B live） | 定性 | 下一步（未获授权，未执行） |
|---|---|---|---|---|
| 1 | ~~A3 议程体 3/4~~ **已在 rev-C 解决：4/4 = 100%** | rev-C s3-cp-0004 254 → **146 字**（条目数 lint 生效）；带宽 120–210 未动 | 已修复 | 保留为回归观察项：若后续模型再次超条，lint 会双重告知（篇幅 + 条目数） |
| 2 | **A1 判分 严格 55.0% < v4 基线 65.0%** | real-0007/0008/0012/0014 由 v4 pass → rev-B fail（tense / misbind / untrace_num） | **内容层**：模型重写后正文更短（300–640 带）且要点集中，触发评分器时态/语义错绑/数字溯源启发式；装配层 20/20 无责 | 若以判分为目标，需调 300–640 带或补充「不要写完成态/时限错绑」的提示；属内容层改动，须 lead 决策 |
| 3 | 解读体「宁短勿长」→ omission | s3-lx-0001 287→163 字，触发 omission；解读体 A3 100% 落带但严格率 60% | 体例字数带与内容覆盖的取舍 | prompt 目标可从「130–400、宁短勿长」改为「150–250 且覆盖材料要点」；待授权 |
| 4 | live 与 v4 存量成稿不逐字节 | 端到端 0/20（模型重写，预期） | 断言口径 | A1 判据=装配层；端到端只作信息项 |
| 5 | 岱岳 7 条存量错配未修 | 4 条 kind 错配 + 3 条领学变体 | 设计取舍（E190） | 见 STYLE-DECISIONS.md §3；修则破坏 A1 |
| 6 | 回归口径变更 | 旧口径 26/27、新口径 27/27 | 已登记（§7.5） | rev-A 与 rev-B 回归数字不可横比 |
| 7 | rev-A 作废 | 污染窗口 19:18–19:28 | 已标 _revA_VOID | 保留作对照，不删 |
| 8 | **回归 2 条格式抖动**（rev-C） | dc-0030/dc-0032 在第一次 check_draft 前输出裸 <tool_call>（finish_reason=stop），runner 判无效后重试，最终交付正常 | 模型/引擎格式抖动，非 rev-C 改动（§7.13.3） | 列入「2 条重跑」待办；不改断言、不过滤文本 |

---

## 6.4 rev-B 修复（详见 _e197_v5/REVB-FIXES.md）

| # | 问题 | 定性 | 改点 | rev-B 重放结果 |
|---|---|---|---|---|
| 1 | A3 议程体 cp-0002 = 116 字（下限 120） | 机制缺口（lint 下限 0.75×120=90 不报 + prompt「宁短勿长」） | 短带（lo≤220）用精确 lint 阈值 + 长带留 10%/5% 余量；议程 brief 改「目标 150–200 / 硬范围 120–210 / 每条 40–60 字」 | lint 现在对 116 字报「过短」；带宽未动；字数需模型重写，**待重跑** |
| 2 | 回归 dc-0032 ghost=1 | **真回归**（首句保留模型编造的「市委办公室」） | 首句 ghost 拦截 + 叙事体「只删编造主语、保留议题名」 | ghost 1→0、字数 331→326（仍在 300–700）、回归 PASS |
| 3 | 回归 dc-0024 owners_final=15 | **口径失真**（行内枚举；金标 dc-0002/0029/0031 同口径 5/6/4） | assert_v5.owners_metric：行内体例取 owners 槽位，阈值仍 ≤3 | 槽位 owners=1、回归 PASS；表内同时打印文本口径=15 |
| 4 | 附带：叙事体「由X牵头」重复 / 题名噪声 / 「：。」 | 装配缺陷 | action 已含牵头词则不补牵引语；_topic() 清洗；_sentence_end() | 质检 0 问题；dc-0024/0032/cp-0003 可读 |
| 5 | 附带：议程体首句被 ghost 拦截误伤 | 过度拦截（cp-0003 127→92 掉带） | 议程体豁免首句 ghost 拦截（报送单位常来自页面上下文） | cp-0003 回到 127 字、在带 |

rev-B 重放（live 已提交对象 + 新装配，_e197_v5/_revb_preview/）：
回归 **27/27**（rev-A 26/27）；判分 严格 **48/71=67.6%**、宽松 **66/71=93.0%**
（rev-A 45/71、62/71；v4 基线 47/71、68/71）；岱岳 20 条装配仍 **20/20 逐字节**。

---

## 6.5 首轮 live（rev-A）结果 —— **作废，仅作对照**

时间：2026-11-30 19:18:24–19:28:57（71 条，633 s；轮询作业在 health UP 后自动启动。
该窗口与 GPU 锚点等价测量重叠，lead 已判定锚点作废重测，故本批 live 数字同样不作正式结论）。

| 项 | rev-A 结果 | 备注 |
|---|---|---|
| 产物 | _e197_v5/runs/ 71/71（含 structured.json） | 保留作对照，重跑时 --overwrite |
| A1 装配层 | 20/20 PASS | 端到端 vs 存量 0/20（模型重写，预期） |
| A1 判分（岱岳） | 严格 12/20=60.0% / 宽松 18/20=90.0% | 严格低于基线 65%；掉分条目 real-0008/0012/0014（misbind/untrace_num 类内容信号） |
| A2 | 51/51、括注 0/51 PASS | — |
| A3 | 确定 17/20=85%、叙事 31/32=97%、解读 15/15=100%、议程 3/4=75% → **FAIL** | cp-0002 116 字 |
| 回归 | 25/27 | dc-0032（ghost）、dc-0024（口径） |
| 全量判分 | 严格 45/71=63.4% / 宽松 62/71=87.3% | 作废对照 |

> 注意：rev-A 的岱岳严格 60% **不是** rev-B 的预期值——rev-B 只改了装配层与非议程 prompt，
> 岱岳的掉分来自模型重写与 prompt 字数带（300–640），需要用 rev-B 重跑才能得到正式数字。

---

## 6.6 judge 校准准备（E3.1 复用）

- 脚本：_e197_v5/judge_e197.py（复用 arm_e3_1.py 的 rubric 组装 / 调用 / 阶梯 / 投票，
  **不改** arm_e3_1.py 与 judge_rubric_v2.md）。
- key：只从 C:\Users\ASUS\Desktop\我的API.txt 第 2 行读，写入**进程环境变量**，
  不落盘不打印；控制台与产物里只有掩码 sk-97e…2b50。
- 模式：--mode smoke|sample|all、--subset all|daiyue、--style-hint（体例说明口径）、
  --runs <dir>（可对 rev-A / rev-B 任一批产物判）。
- **冒烟已跑**（1 条 s3-real-0001）：overall=合格、fabrication=none、E0=pass、
  4.8 s、tokens in=3232（cache hit 1536 / miss 1696）+ out=323 → **≈¥0.0047/条**。
  按此估算：71 条全量 ≈ **¥0.33**、20% 抽检 14 条 ≈ **¥0.07**（不含重试与投票）。
- 体例说明的必要性：rubric v2 的 S3 structure 轴写的是岱岳体例（「会议确定」起笔+分条），
  对叙事/解读/议程体会系统性扣分 → --style-hint 口径把体例写进 user prompt，
  两口径并列报告，供 lead 决定是否升 rubric v3。

---

## 7. rev-B live（上一轮；**最终验收见 §7.13**）

- 时间：2026-11-30 19:36:33–19:45:22（71 条，累计 535 s，串行单请求，temperature=0）
- 目录：_e197_v5/live-revB/（rev-A 目录 _e197_v5/runs 保留并标 _revA_VOID）
- run_class：ok 70 / loop_exhausted 1（s3-lx-0013，预算耗尽后由兜底链强制交付）
- 结论：**A1 装配 PASS / A1 判分 FAIL / A2 PASS / A3 FAIL / 回归 27/27 / probe PASS / mtimes PASS → 总判定 FAIL**

### 7.1 A1（岱岳 20 条）

| 项 | 结果 |
|---|---|
| 装配层逐字节（live 结构化对象 → v5.assemble == v4.assemble_minutes == live 成稿） | **20/20 PASS** |
| 端到端 vs v4 存量成稿（信息项，不作判据） | 0/20（模型重写，预期） |
| 判分·岱岳 严格 | **11/20 = 55.0%**（v4 基线 65.0%）→ **FAIL** |
| 判分·岱岳 宽松 | **18/20 = 90.0%**（≥73.3% 门槛 → 达标） |
| 判分·全量 严格 / 宽松 | 48/71 = 67.6% ／ 65/71 = 91.5% |

判分口径判定：任务书写「判分 ≥73.3%」未指定口径，本项目**双口径并列**；本报告的 A1 判分门槛
预登记为「宽松 ≥73.3% **且** 严格 ≥65.0%（不劣于 v4 基线）」→ 宽松达标、严格不达标，**记 FAIL**。
不因为宽松 90% 好看就只报宽松。

岱岳 9 条严格失败明细（rev-B live）：

| id | rev-B 信号 | rev-B 字数 | v4 信号 / 字数 |
|---|---|---|---|
| s3-real-0004 | tense, omission | 438 | omission / 410 |
| s3-real-0005 | acc_fail, tense, action_unsup | 317 | acc_fail, action_unsup / 265 |
| **s3-real-0007** | tense | 398 | **pass** / 352 |
| **s3-real-0008** | misbind | 580 | **pass** / 354 |
| s3-real-0010 | deadline, misbind, r3_low | 402 | misbind / 357 |
| **s3-real-0012** | misbind | 434 | **pass** / 430 |
| **s3-real-0014** | untrace_num, misbind | 490 | **pass** / 585 |
| s3-real-0017 | generic | 457 | generic, tense / 273 |
| s3-real-0019 | misbind | 470 | misbind, omission / 376 |

其中 4 条（0007/0008/0012/0014）是 v4 pass → rev-B fail；另 5 条 v4 本就是 fail。
信号类型全是**内容层**（tense/misbind/untrace_num/omission/generic），与装配层无关
（装配层 20/20）。根因是模型重写后的正文更短（prompt 的 300–640 带 vs v4 的 300–700）
且内容点更集中，触发了评分器的时态/语义错绑/数字溯源启发式。

### 7.2 A2（非岱岳 51 条）

| 项 | 结果 |
|---|---|
| 首句族命中（vs 金标首句族） | **51/51 PASS**（≥46/51） |
| not_stated 括注（非岱岳） | **0/51 PASS**（v4 为 46/51） |

### 7.3 A3（篇幅落带，主口径=E190 金标实测带）

| 体例 | 条数 | 落带 | 带 | prompt 带落带 | 带外条目 |
|---|---|---|---|---|---|
| 确定体 | 20 | 19/20 = **95%** | 192–636 | 19/20 = 95% | s3-real-0020（803 字） |
| 领学体 | 0 | – | 247–708 | – | – |
| 叙事体 | 32 | 32/32 = **100%** | 181–1177 | 22/32 = 69% | 无 |
| 解读体 | 15 | 15/15 = **100%** | 131–401 | 15/15 = 100% | 无 |
| 议程体 | 4 | 3/4 = **75%** | 120–203 | 3/4 = 75% | **s3-cp-0004（254 字）** |

→ **A3 FAIL**：议程体 75% < 80%（n=4 时 80% 门槛等价于 4/4）。

**FAIL 定位**：s3-cp-0004 拼装 254 字，超上限 203/210。该条在 check_draft 里**已被明确告知**
「篇幅过长（按议程体拼装后 254 字），本类体例应 120–210 字」（见其 meta.checks=3），
但模型仍按 5 条 actions 提交——这是**模型未遵守 lint 反馈**，不是装配或带宽问题：
- 带宽未动（120–210，E190 金标实测 120–203）；
- 装配层不做内容裁剪（裁剪会造成 omission，属内容层改动）；
- 可行动的下一步：给议程体加**条目数 lint**（「actions 应 1–2 条，当前 5 条」），
  把「254 字」翻译成模型能直接执行的动作；需再跑一轮 live 验证（未获授权，未执行）。

对照：rev-A 的带外是 cp-0002（116 字，下限差 4 字）；rev-B 的精确短带 lint 已生效
（cp-0002 本轮 154 字，已落带）。

### 7.4 回归集（新旧口径同表）

| 口径 | rev-A（作废对照） | rev-B（正式） |
|---|---|---|
| 旧口径（owners_final 文本行内解析） | 25/27 | **26/27**（dc-0024 owners=15） |
| 新口径（行内体例取 owners 槽位，阈值仍 ≤3） | 26/27 | **27/27 PASS** |

**rev-A 与 rev-B 的回归数字不可直接横比**：口径变更发生在两批之间（见 §7.5）。
同口径下 rev-B 全过 27/27；旧口径下唯一失败是 dc-0024，属已登记的口径失真。

### 7.5 口径变更登记（本次交付的两处口径调整）

**(1) owners_metric：文本行内解析 → 行内体例取 owners 槽位**

| 项 | 旧口径 | 新口径 |
|---|---|---|
| 计算方式 | 从「牵头/配合行」用 extract_orgs 数单位 | 叙事/议程/解读体读 structured.json 的 owners 槽位；确定体/领学体仍用文本解析 |
| dc-0024 值 | **15** | **1**（[区政府办公室]） |
| 阈值 | ≤3 | **≤3（未动）** |
| 断言 | 保留 | **保留（未删、未放宽）** |
| 依据 | — | 金标同口径：dc-0002=5、dc-0029=6、dc-0031=4（金标自己就 >3）→ 文本代理在行内体例上已不等价于 owners 槽位 |
| 影响 | rev-A 25/27 | rev-B 26/27（旧）/ **27/27（新）** |

**(2) lint 篇幅阈值：统一 0.75×lo / 1.2×hi → 短带精确、长带 0.9/1.05**

| 项 | 旧 | 新 |
|---|---|---|
| 短带（lo≤220：议程 120、解读 130） | 0.75×lo 起判（议程 90） | **精确 lo / hi**（议程 120/210） |
| 长带（确定/叙事/领学） | 0.75×lo / 1.2×hi | 0.9×lo / 1.05×hi |
| 带宽本身 | 120–210 等 | **未改**（STYLE_PROFILE.band 与 band_gold 均未动，assert_v5 --offline 的 A3-机制断言逐体例校验） |
| 依据 | — | 议程 116 字 vs 下限 120 被 90 起判漏过（rev-A cp-0002） |
| 误报证据 | — | 若**全用精确带**，rev-A live 提交上会报 **16/71**（确定 1 短+3 长、叙事 10 短+1 长、议程 1 短），故长带留余量 |

### 7.6 rev-A（作废）与 rev-B（正式）对照

| 维度 | rev-A（污染窗口，作废） | rev-B（正式） |
|---|---|---|
| 时间 | 19:18:24–19:28:57 | 19:36:33–19:45:22 |
| A1 装配 | 20/20 | **20/20** |
| A1 判分 岱岳 严格/宽松 | 60.0% / 90.0% | 55.0% / 90.0% |
| A2 首句族 / 括注 | 51/51 / 0 | **51/51 / 0** |
| A3 | 确定 85、叙事 97、解读 100、议程 75 → FAIL | 确定 95、叙事 100、解读 100、议程 75 → FAIL |
| 回归（旧口径） | 25/27 | 26/27 |
| 回归（新口径） | 26/27 | **27/27** |
| 全量判分 严格/宽松 | 63.4% / 87.3% | 67.6% / 91.5% |

按 origin（两批各自独立跑，模型重写，仅作趋势参考）：

| origin | rev-A 严格/宽松 | rev-B 严格/宽松 |
|---|---|---|
| daiyue | 60.0% / 90.0% | 55.0% / 90.0% |
| decheng | 59.4% / 84.4% | **75.0% / 96.9%** |
| lixia | 73.3% / 86.7% | 60.0% / 80.0% |
| chiping | 75.0% / 100% | **100% / 100%** |

两批的差异（除 rev-B 修复外）主要来自模型重写：例如 lixia 的 lx-0001 从 287 字缩到 163 字，
触发 omission；dc 的 ghost 修复后严格率从 59.4% 升到 75.0%。

---

### 7.7 judge 双口径（rev-B 轮；rev-C 见 §7.13.4）

- 对象：_e197_v5/live-revB 71 条；judge deepseek-chat，temperature=0，脚本强制阶梯推导 overall。
- 两口径：**rubric v2 原样** / **--style-hint**（只在 user prompt 补一句体例说明，**不改 rubric 文件**）。
- 产物：_e197_v5/judge/judge_all.jsonl、judge_all_stylehint.jsonl、judge_table_all.md、
  judge_sample.jsonl、judge_sample_stylehint.jsonl、judge_table_sample.md。
- 费用（4 次调用批次合计）：**¥0.8654**（全量 0.4000 + 全量 hint 0.4057 + 抽检 0.0292 + 抽检 hint 0.0305）。

| 口径 | 合格 | 边界 | 不合格 | 合格率 | 与 E0 严格判定一致 |
|---|---|---|---|---|---|
| rubric v2 原样 | 20 | 13 | 38 | **28.2%** | 42/71 = 59.2% |
| --style-hint | 19 | 18 | 34 | **26.8%** | 45/71 = 63.4% |

按 origin（两口径并列）：

| origin | v2 原样 | style-hint |
|---|---|---|
| daiyue | 8/20 = 40.0% | 8/20 = 40.0% |
| decheng | 10/32 = 31.2% | 10/32 = 31.2% |
| **lixia** | **0/15 = 0.0%** | **0/15 = 0.0%** |
| chiping | 2/4 = 50.0% | 1/4 = 25.0% |

**关键发现（必须上报，不修饰）**：

1. **解读体（历下 15 条）在两口径下 judge 合格率都是 0%**，主因是 rubric v2 的 S3 structure 轴
   写死岱岳体例：judge 证据反复写「未以『会议确定/会议指出』起笔，不符合会议纪要议定事项的体例」
   （15 条里 structure 轴普遍 2–3）。--style-hint 只在 user prompt 说了一句体例，
   压不过 rubric 里成文的轴定义，所以 0% 没变（只是不合格 14→13、边界 1→2）。
   → 这是**评测口径 vs 用户拍板的体例选择**的冲突（DESIGN R5 已预警），不是 runner 能单方面解决的；
     要么升 rubric v3（把 S3 structure 轴改成分体例判据，style-hint 内容进 system 的 S3 分支），
     要么回退解读体。**由 lead 决策。**
2. **judge 比 E0 严得多**：E0 严格 48/71=67.6%、宽松 65/71=91.5%，judge 合格率仅 28.2%。
   judge 抓到的是 E0 没有信号的内容问题：时态反转（成绩写成待办）、无依据要求层（requirement）、
   逐句转写（transcription）。抽检 14 条的人工核对表见 judge_table_sample.md。
3. **解读体有 4/15 首句直接抄了页面导语**（lx-0002/0005/0010/0015，形如「2024年8月21日，杨福涛同志
   主持召开区政府常务会议…解读如下」）。原因：fill_opening 只在**回退材料首句**时跳过导语，
   模型自己把导语写成 opening 时被原样保留（opening_rule=model）。属可修的装配缺陷：
   解读体 opening 命中导语模式（LEDE_HOLD/「解读如下」/日期+主持召开）应强制回退到材料首个实质段落。
   **需改代码 + 重跑历下 15 条（约 1 分钟）或全量（约 9 分钟），未获授权，未执行。**
4. style-hint 口径下 chiping 反而 2/4→1/4（cp-0004 由「合格」变「边界」）：说明该 hint 不是单调改进，
   两口径必须并列报，不能只挑好的。

---

### 7.8 岱岳 20 条 judge 切片（rev-B 轮；**rev-C 重测见 §7.13.4**）

任务书 A1 的 **73.3% 门槛历史上是 judge 合格率**（judge-sample-v3 的 11/15），
**不是 E0 严格/宽松口径**，两者不可混用。单列如下（_e197_v5/judge/judge_table_daiyue.md）：

| 口径 | n | 合格 | 边界 | 不合格 | 合格率 | 对 73.3% 门槛 |
|---|---|---|---|---|---|---|
| rubric v2 原样 | 20 | 8 | 5 | 7 | **40.0%** | **未达标** |
| --style-hint（敏感性分析，不进主口径） | 20 | 8 | 6 | 6 | **40.0%** | 未达标 |

→ **A1 判分按历史口径（judge 合格率）为 FAIL**：40.0% < 73.3%。
E0 口径（严格 55.0% / 宽松 90.0%）是另一把尺子，并列报告但**不替代** judge 口径。
两者差异的原因：E0 只有 4 个宽松信号，judge 会抓时态反转、无依据要求层等语义问题。

### 7.9 20% 抽检一致率（rev-B 轮；**rev-C 重测见 §7.13.5**）

表：_e197_v5/judge/judge_table_sample.md（列：id / 场景（体例）/ E0 判定 / judge v2 / judge hint / 理由摘要 / 严格一致 / 宽松一致）。

| 口径 | 严格一致（边界算不一致） | 宽松一致（边界算一致） |
|---|---|---|
| rubric v2 原样 | **7/14 = 50.0%** | **10/14 = 71.4%** |
| --style-hint | 6/14 = 42.9% | 11/14 = 78.6% |

→ **两口径均低于 80% 门槛**。按 lead 的规则「≥80% 才采信」，**本轮 judge 数据只作参考，
不作采信依据**。分歧结构（已逐条核对）：7 条不一致里
- 5 条是 **judge 更严**（judge 不合格 / E0 pass）：dc-0006（把传达学习写成「听取汇报」）、
  dc-0021（成绩写成绩效待办）、dc-0026（生造「经研究决定」议定事项）、real-0001（成绩数据搬进待办）、
  lx-0001（照搬材料背景段）；
- 2 条是边界口径差异（cp-0001、lx-0011，judge 判边界、E0 pass）；
- **没有出现「judge 判合格而 E0 fail」**（judge 漏报）的情况。

### 7.10 口径登记补充：owners_metric 是否影响 E192（227 行）结论

**不影响，影响量 0 行。** 依据：

1. owners_metric 只定义在**新文件** assert_v5.py（grep 全目录仅此一处定义/调用）；
2. score_agent_eval_v5.py **未改动**：md5 a16834f06fb8… 与会话基线一致（受保护断言 PASS），
   且其 import 只有 score_agent_eval / _v2 / _v3 / _v4，**不 import** assert_v5
   也**不 import** 
un_agent_eval_v5；
3. E192 的 227 行重算与 27 条回归走的是 scorer 内部的 owners_final 与 eval_assert，
   与 assert_v5.py 的包装口径无关；
4. lint 阈值改动只在新 runner 
un_agent_eval_v5.py，E192 的重算只读 output.md，不经过它。

→ **E192 的 227 行判分、27 条回归、双口径结论均保持原样**；
owners_metric 只影响本报告 §7.4 的 v5 回归表，且表中已同时打印旧口径值（15）与新口径值（1）。

**集合口径澄清（verifier 指出的易混点）**：E192 的 **D 组 71 条**（存量 corpus，

uns/agent-s3-v4，strict **66.2%**）与本轮 **live-revC 71 条**（_e197_v5/live-revC，
strict **63.4%**）是**两套不同产物集合，不可横比**——前者是 E192 重算用的存量批次，
后者是 v5 体例自适应跑出的新批次。
_e197_v5/score/scored_v5.jsonl 的 group 字段本轮写作 **5**（不是 d）；
d 专指 E192 存量批次（
uns/agent-s3-v4），不要把两者的 strict/loose 数字放在同一列比较。

### 7.11 rev-C 候选改动（A+B 已改码，等 GPU；**未调用 6017**）

| # | 改动 | diff 要点 | 离线验证 |
|---|---|---|---|
| A | 解读体 opening 拒绝页面导语 | 新增 _LEDE_OPEN（日期+主持召开/解读如下）；fill_opening 解读体分支 keep_ok and not _MEETING_VOICE and not _LEDE_OPEN 才保留模型首句，否则回退 _interp_first_sentence；后者新增跳过「（一）小标题。」并取其后首句 | 4 条（lx-0002/0005/0010/0015）重放：首句不再抄导语，改为材料实质句 |
| B | 议程体条目数 lint | lint_structured 增：style==议程体 and len(actions)>2 → 「本类体例 actions 应 1–2 条（当前 N 条）…篇幅仍按 120–210 字判（当前 M 字）」 | cp-0004 现在**双告知**：篇幅过长 254 + actions 5 条；裁到 2 条后 lint「通过」；**带宽/字数阈值未动** |

离线回归：assert_v5.py --offline **exit 0（A1 20/20、A2 51/51、A3 机制 PASS）**、
--selfcheck PASS、假引擎回路 PASS、内容层 AST 17+8 PASS。
**rev-C 验收以 live 为准**；当前离线重放数字不作为 rev-C 结论。

---

### 7.12 口径裁定与已知残余弱点（按 lead 裁决落实）

**(1) rubric v3：本轮不升、不改冻结版（驳回）。**
解读体 judge 0/15 记为**评测仪器偏差**：rubric v2 的 S3 structure 轴写死岱岳体例
（「会议确定」起笔+分条），而 E190 设计（用户拍板）把历下 15 条对齐为解读体自述体。
两者冲突在 DESIGN R5 已预警，属**口径 vs 体例选择**问题，不是 runner 缺陷。
--style-hint 仅作**敏感性分析**（19/71），**不进主口径**；是否升 v3 由用户在下一轮定。

**(2) A1 严格 55%：不做 prompt 调优冲分（暂缓 D）。**
按「已知残余弱点」记录，不通过调 prompt 把分数当目标。事实：

eal-0007/0008/0012/0014 由 v4 pass → rev-B fail（tense / misbind / untrace_num），
根因是模型重写后正文更短（prompt 300–640 带）且要点更集中，触发评分器的时态/语义错绑/数字溯源启发式；
**装配层 20/20 逐字节，无责**。该 4 条不修，保留为已知上限。

**(3) A1 判分口径统一。**
任务书 73.3% 门槛 = **judge 合格率**（§7.8），不是 E0 宽松/严格；报告内两者并列但**不互相替代**：
judge 口径 40.0% → FAIL；E0 严格 55.0% / 宽松 90.0% → 严格 FAIL、宽松达标。

---

## 7.13 rev-C 正式 live（**最终验收口径**）

- 时间：2026-11-30 19:57–20:07（71/71，6017 独占，跑完即释放）
- 目录：_e197_v5/live-revC/（rev-A _revA_VOID、rev-B 保留标 superseded，均未删）
- 代码：rev-C = rev-B + A（解读体拒绝导语）+ B（议程体条目数 lint），见 _e197_v5/REVC-DIFF.md
- **总判定：A1 装配 PASS / A2 PASS / A3 PASS / A1 判分 FAIL / 回归 25/27 FAIL / probe+mtime PASS**

### 7.13.1 验收表

| 断言 | 判据 | rev-C 结果 | 判定 |
|---|---|---|---|
| A1 装配 | 20/20 逐字节 | **20/20**（live 结构化对象 → v5.assemble == v4.assemble_minutes == 成稿；端到端 vs 存量 0/20 为信息项） | **PASS** |
| A1 判分（judge 口径，历史 73.3%） | judge 合格率 ≥73.3% | 岱岳 **9 合格 / 5 边界 / 6 不合格 = 45.0%**（hint 50.0%；rev-B 为 40.0%，**已重测，非沿用**） | **FAIL** |
| A1 判分（E0 双口径，并列） | 严格 ≥65%、宽松 ≥73.3% | 岱岳 严格 11/20=**55.0%**、宽松 17/20=**85.0%**；全量 45/71=63.4%、65/71=91.5% | 严格 FAIL / 宽松 PASS |
| A2 | ≥46/51 且括注=0 | 首句族 **51/51**、括注 **0/51** | **PASS** |
| A3 | 各体例落带 ≥80% | 确定 **19/20=95%**、叙事 **31/32=97%**、解读 **15/15=100%**、议程 **4/4=100%** | **PASS** |
| 回归 | 27/27 | **25/27（新口径）**；旧口径 24/27；失败 = dc-0030/dc-0032（parse_fail）+ 旧口径 dc-0024（owners 文本=15） | **FAIL** |
| 受保护文件 | mtime/md5 | 7 文件未变，E192 pre 历史比对 0 不符 | **PASS** |

> **集合口径**：本表全部数字来自 _e197_v5/live-revC（71 条新批次，group=v5）；
> **不要**与 E192 D 组存量批次（
uns/agent-s3-v4，strict 66.2%）横比——两套集合不同（详见 §7.10）。

### 7.13.2 A3（本轮最实改进）

| 体例 | n | 落带（金标实测带） | 带 | prompt 带落带 |
|---|---|---|---|---|
| 确定体 | 20 | 19 = **95%** | 192–636 | 18/20 = 90% |
| 叙事体 | 32 | 31 = **97%** | 181–1177 | 21/32 = 66% |
| 解读体 | 15 | 15 = **100%** | 131–401 | 15/15 = 100% |
| 议程体 | 4 | 4 = **100%** | 120–203 | 4/4 = 100% |

- 议程体由 rev-B 的 3/4 → **4/4**：s3-cp-0004 254 → **146 字**（条目数 lint 生效），**带宽未动（120–210）**；
- 仍带外 2 条（均不影响 80% 门槛）：s3-real-0020 834 字（>636）、s3-dc-0007 1178 字（>1177，超 1 字）；
- A 修复生效：lx-0002/0005/0010/0015 首句 opening_rule=material，不再抄页面导语。

### 7.13.3 回归 25/27：定性（按 lead 要求，未改断言、未过滤文本）

失败 2 条 = s3-dc-0030、s3-dc-0032，断言 parse_fail == false 不过（trajectory 里出现裸 <tool_call> 文本）。

| 检查 | 证据 |
|---|---|
| ① rev-C 两条裸文本出现的**位置** | **step 2，即第一次 check_draft 之前**（step 1 只有 
ead_material）。此前模型**没有收到任何 lint 反馈**，因此**不可能**是「篇幅过短」重试的副产物——你的假设在这两条上不成立 |
| ② rev-B 同两条的对照 | step 2 是**正常的 check_draft 函数调用**（无裸文本），此后 step3/step4 正常 |
| ③ 长带低限 0.75 vs 0.9 的量化 | 叙事体**终稿**低于 225（0.75×300）：rev-B **1/32**、rev-C **2/32**；低于 270（0.9×300）：rev-B 4/32、rev-C 5/32。影响面 1–3 条，且都发生在 check_draft **之后**，无法解释 step 2 的裸文本 |
| ④ 结论 | 属**模型/引擎的函数调用格式抖动**（finish_reason=stop + 正文里写 <tool_call>{...}，JSON 还在中途截断）；runner 按 W2-3 判「无效输出，重试」后继续，**两条最终交付正常**（run_class=ok；dc-0032 为 degraded 但成稿 797 字、非空），**无数据丢失** |
| ⑤ 低限是否回 0.75 | **建议保持 0.9**：回 0.75 只会让更多叙事体停在下限以下（prompt 带 300–700 的落带已只有 66%），对 A3 主口径（181–1177）没有帮助，也治不了 step 2 的格式抖动；**不为了过断言改断言，也不过滤 <tool_call> 文本外泄** |
| ⑥ 待办 | 「2 条重跑」列入下轮（GPU 空时只跑 dc-0030/dc-0032 两条即可验证是否可复现） |

#### 7.13.3b 救援尝试（lead 授权 → 复现 → 已回滚）

- 实现：只读工具（
ead_*/list_*/get_*/	ask_status）的截断 JSON 救援
  （补 "+]}/} 闭合），写工具一律不救援；救援记 
ule/truncated_at/原文/rescued_calls。
- 单测 12/12 PASS（nesting / 缺闭合 / 截断 3 正例 + 写工具 2 反例 + 只读判定 6 条）。
- **2 条 ×3：6/6 
un_class=ok 但 parse_fail=True、
ecovered_calls=0、
escue_events=0**
  —— 救援根本没触发：两条吐出的是 check_draft（写工具），按授权不救援。
- **不可达性（两条独立原因）**：① 出问题的工具是写工具，不在救援白名单；
  ② 即使救援，parse_fail_of 只要看到 
ecovered_tool_call 或 
ecovered_calls>0 就判 True
  ——**「可审计救援」与「parse_fail=false」在现有断言下互斥**（要 false 只能静默修补/过滤原文，均被禁止）。
- 回归 27 条（救援版重跑，24 item）：**24/27** = dc-0030/0032（稳定 parse_fail）+
  s3-real-0004（本次 draw 出现 generic，属跨轮不稳定，不替换正式批次 25/27）。
- 按 lead 第 6 条**已回滚**：救援块从 
un_agent_eval_v5.py 移除，归档
  _e197_v5/_rescue_rolled_back/ 与 _e197_v5/RESCUE-ATTEMPT.md；回滚后 --selfcheck PASS、
  --offline exit 0。
- **定稿**：**回归 25/27**，dc-0030/dc-0032 记为**模型侧稳定格式缺陷（12/12 复现）**，
  runner 重试后交付正常、无数据丢失，raw 证据保留，不做静默修补。

### 7.13.4 judge（rev-C 重算，不沿用 rev-B）

| 口径 | 合格 | 边界 | 不合格 | 合格率 | 与 E0 严格一致 |
|---|---|---|---|---|---|
| 全量 71 · rubric v2 原样 | 15 | 17 | 39 | **21.1%** | 见 judge_table_all.md |

| origin | 合格 | 边界 | 不合格 | 合格率 |
|---|---|---|---|---|
| daiyue | 9 | 5 | 6 | **45.0%** |
| decheng | 6 | 9 | 17 | 18.8% |
| lixia | 0 | 1 | 14 | **0.0%** |
| chiping | 0 | 2 | 2 | 0.0% |

- **岱岳 20 条切片（A1 判分历史口径）**：v2 **45.0%**、style-hint 50.0% → **未达 73.3%**（rev-B 为 40.0%，本轮重测后 +5pp，但结论不变：FAIL）。
- 解读体 0/15 **两轮一致**（rev-B 0/15、rev-C 0/15）→ 确认为**仪器偏差**（rubric v2 S3 structure 轴写死岱岳体例），
  按 §7.12 裁定：不升 v3、style-hint 仅敏感性分析（本轮岱岳切片 50.0%）、**不进主口径**。
- 费用：rev-C judge 全量 ¥0.2031 + 岱岳 hint ¥0.0601 + 抽检两口径 ¥0.0290/¥0.0359。

### 7.13.5 20% 抽检一致率（rev-C，14 条）

| 口径 | 严格一致（边界算不一致） | 宽松一致（边界算一致） |
|---|---|---|
| rubric v2 原样 | **5/14 = 35.7%** | **9/14 = 64.3%** |
| --style-hint | 5/14 = 35.7% | 8/14 = 57.1% |

→ **两口径均 < 80%**。按 lead 规则与 **E189 12A.2 校准制**：**judge 数据只作参考、不采信**；
本轮 judge 结论（含岱岳 45.0%）只用于暴露问题方向，不作为验收依据。逐条见 judge_table_sample.md。

### 7.13.6 与 rev-B 的对照（趋势，非横比）

| 维度 | rev-B | rev-C |
|---|---|---|
| A3 | 议程 3/4（cp-0004 254） | **议程 4/4（cp-0004 146）** |
| 回归（新/旧） | 27/27 · 26/27 | 25/27 · 24/27（2 条格式抖动） |
| E0 岱岳 严格/宽松 | 55.0% / 90.0% | 55.0% / 85.0% |
| E0 全量 严格/宽松 | 48/71 · 65/71 | 45/71 · 65/71 |
| judge 岱岳（v2/hint） | 40.0% / 40.0% | **45.0% / 50.0%** |
| judge 全量（v2） | 28.2% | 21.1% |
| 抽检宽松一致（v2） | 71.4% | 64.3% |

---

## 8. 复核命令（可直接复跑）

```powershell
# 工作目录
cd C:\Users\ASUS\Desktop\agent开发项目\s3-eval

# 1) 离线三条断言（不需 GPU / 不需网络）—— 期望 exit 0
python assert_v5.py --offline

# 2) 运行器离线自检（体例判定覆盖 + 确定体拼装 vs v4 逐字节 + 三体例冒烟）—— 期望 exit 0
python run_agent_eval_v5.py --selfcheck

# 3) 判定器未被污染 —— 期望末行 OK
python style_probe.py check

# 4) live 断言（引擎就绪后）—— 读 _e197_v5/runs
python assert_v5.py --live

# 5) 全量 live 跑（引擎就绪后；会跳过已有非空产物，--overwrite 强制重跑）
python run_agent_eval_v5.py --engine dsh

# 6) 一键轮询 + live 流水线（最多等 60 分钟）
python _e197_v5/poll_and_run.py

# 7) live 代码路径干跑（合成产物，不是 live 证据）
python _e197_v5/_build_synthetic_runs.py
python assert_v5.py --live --runs _e197_v5/_selftest_runs

# 8) 内容层零改动 + 回路测试（不需引擎）
python _e197_v5/_check_content_layer.py     # 期望：17/17 函数 + 8/8 常量 AST 相同
python _e197_v5/_test_runner_loop.py        # 期望：5 条回路 + 2 条反向用例 PASS

# 9) rev-B 重放（live 已提交对象 + 新装配；不改引擎）
python _e197_v5/_revb_preview.py            # -> _e197_v5/_revb_preview/
python assert_v5.py --live --runs _e197_v5/_revb_preview

# 10) judge 校准（消耗 DeepSeek API，不需要 GPU；key 仅进进程环境）
python _e197_v5/judge_e197.py --mode smoke                    # 1 条冒烟（≈¥0.005）
python _e197_v5/judge_e197.py --mode sample                   # 20% 抽检 14 条 + 对照表
python _e197_v5/judge_e197.py --mode all --subset daiyue      # 岱岳 20 条
python _e197_v5/judge_e197.py --mode all                      # 全量 71 条（≈¥0.33）
python _e197_v5/judge_e197.py --mode all --style-hint         # 体例说明口径（并列报告）
```

---

## 9. 附：断言日志摘要

**离线（_e197_v5/assert/assert_offline.txt，exit 0）**

`
v4 存量成稿反向解析：71/71 完整，不完整 0 []
[A1] PASS  byte-identical 20/20；v4.assemble_minutes vs v5.assemble 同对象一致 20/20
     判分（岱岳 20 条，v5 评分器双口径）：严格 13/20=65.0% ｜ 宽松 17/20=85.0%
[A1-判分] PASS  宽松口径 85.0% ≥ 73.3%；严格口径 65.0%
[A2] PASS  首句族命中 51/51；not_stated 括注 0 处 / 0 条
[A3-机制] PASS ×17（带值 5 / 金标实测带 5 / prompt 注入 5 / lint 2）
[probe] PASS  style_probe.py check exit=0
[mtimes] PASS  与基线一致（本次会话内未变）；E192 pre 历史比对 0 处不符
离线结论：A1 PASS / A1判分 PASS / A2 PASS / A3(机制) PASS / probe PASS → 总判定 PASS
`

**rev-C live（_e197_v5/assert/assert_live.txt，最终）**

`
v5 产物：71/71 条
[A1] PASS   装配层 byte-identical 20/20（端到端 vs 存量 0/20，信息项）
     判分（岱岳 20 条）：严格 11/20=55.0% ｜ 宽松 17/20=85.0%
     判分（全量 71 条）：严格 45/71=63.4% ｜ 宽松 65/71=91.5%
[A1-判分] FAIL   严格 55.0%（需 ≥65.0%，未达）｜宽松 85.0%（需 ≥73.3%，达）→ 严格未达 → FAIL
[A2] PASS   首句族命中 51/51；not_stated 括注 0 处 / 0 条
[A3] PASS   确定 19/20=95% / 叙事 31/32=97% / 解读 15/15=100% / 议程 4/4=100%
[regression] FAIL    v5 25/27（dc-0030/dc-0032 parse_fail：裸 <tool_call> 格式抖动）
[probe] PASS  style_probe.py check exit=0
[mtimes] PASS 与基线一致（本次会话内未变）
live 结论：A1 PASS / A1判分 FAIL / A2 PASS / A3 PASS / 回归 25/27 → 总判定 FAIL
`

**rev-B live（上一轮，_e197_v5/assert/assert_live_revB.txt 保留）**

`
v5 产物：71/71 条
[A1] PASS   装配层 byte-identical 20/20（端到端 vs 存量 0/20，信息项）
     判分（岱岳 20 条）：严格 11/20=55.0% ｜ 宽松 18/20=90.0%
     判分（全量 71 条）：严格 48/71=67.6% ｜ 宽松 65/71=91.5%
[A1-判分] FAIL   宽松 90.0% ≥ 73.3%，但严格 55.0% < 基线 65.0%
[A2] PASS   首句族命中 51/51；not_stated 括注 0 处 / 0 条
[A3] FAIL   不落带的体例：['议程体']（确定 95% / 叙事 100% / 解读 100% / 议程 75%）
             带外：s3-real-0020(803) / s3-cp-0004(254)
[regression] PASS    v5 27/27；v4 基线（对照）27/27
[probe] PASS  style_probe.py check exit=0
[mtimes] PASS 与基线一致（本次会话内未变）
live 结论：A1 PASS / A1判分 FAIL / A2 PASS / A3 FAIL / 回归 27/27 → **总判定 FAIL**
`
