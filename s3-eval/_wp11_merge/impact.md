# 影响报告：把「金标 v2 + 45 篇补语料」并入正式集会发生什么

> 版本化合并就绪包 v1.1 · 生成 2026-11-30 · **本轮不激活**（不改默认路径、不改 loader、不改正式集）
>
> 本文所有数字都来自可复算产物：`versions/versions-manifest.json`、`versions/citation-diff.jsonl`、
> `_wp10_gold/citation-evidence.jsonl`、`_wp10_index/index/_build_stats.json`、
> `_wp10_index/verify/compare.md`。复算入口见 §7。

---

## 0. 结论速览

| 问题 | 答案 |
|---|---|
| 多少条目的 `required_citations` 会变？ | **100/100 条的引用串文本会变**；123 条引用里**实质变化 53 条**（38 页面替代 + 13 补条款号 + 2 条款号修正），纯写法归一 42 条，另有 28 条只是「同一张页面还没入库」 |
| 5 条「不可回答」改标的影响 | r_citation 分母 **95 → 100**；拒答分母 **5 → 0**；WP7 的「拒答正确率 1/5 = 20%」这条结论**失去分母**，不再是可报告指标 |
| 2 条条款号修正能直接并入吗？ | **不能**。两条的金标正文都**并列表述了旧条款号**，且 `forbidden_claims` 明确禁止写错条文号 → 建议 `hold`，转人工裁定（§3） |
| 语料并入后要重建索引吗？ | 要。116 篇 / 2401 块，实测 **94.4 s**（CPU，vector-only），端到端 **105–115 s**（§4） |
| 并入语料后金标档位怎么变？ | **needs_corpus_add 47 → 0，rebuilt 53 → 100**（56 条待补引用全部命中那 45 篇，55 条标题精确相等） |
| 会不会动到原文件？ | 不会。14 个 frozen 源 md5 全程一致，产物只写 `_wp11_merge/`（§7 证据） |

---

## 1. 哪些条目的 `required_citations` 会变

### 1.1 变化面分三类

`versions/s1-eval-set-v1.1.jsonl` 用**追加字段**承载 v2 引用（`required_citations_v2` /
`gold_tier_v2` / `gold_rebuild_v2` / `gem_version`），旧字段 `expected.required_citations` 一个字节没动。
所以「会变」分两种含义，别混：

| 含义 | 数量 | 说明 |
|---|---|---|
| ① v1.1 文件里的旧字段 | **0 条变** | 逐字保留：100/100 行满足「新行 = base 行字节前缀 + `,` + 3 个 v2 字段 + `gem_version`」 |
| ② 若把打分口径切到 v2 字段 | **100 条变** | 每条至少有一条引用串文本不同（书名号、去站点前缀、补条款号、换文件） |

**关键提醒：并入 v1.1 本身不会改变任何分数。** `score_s1_eval_v2.py` 的引用白名单读的是
`expected.required_citations`（字符串列表）；v2 结构化引用在新字段里，scorer 默认**看不见**。
要让 v2 口径生效，必须走「派生 run-set」或改 loader —— 属**激活**动作，本轮未做，见 §5/§6。

### 1.2 123 条引用的实质分类

`versions/citation-diff.jsonl` 逐条给了 `old → new_cite`、两边条款号、旧引用在语料里的落点、
以及分类（`class` 字段）。汇总：

| 分类 | 条数 | 含义 | 是否实质变化 | 需人工复核 |
|---|---:|---|---|---|
| 文件级引用（写法归一） | 14 | 同一文件、条款号不变，只加了《》/去文号尾巴 | 否 | — |
| 页面级引用（写法归一） | 28 | 原本就引问答页，页面不变，只规范了标题写法 | 否 | — |
| 补条款号 | 13 | 原引用只有文件名，v2 补上了具体条款号 | **是（精确化）** | 抽检 |
| file→page 替代（新页面已入库） | 11 | 原引法规文件，v2 改引**原语料里已有的问答页** | **是（降级为页面级）** | 是 |
| file→page 替代（新页面未入库） | 27 | 同上，且新页面就是本轮 45 篇补语料之一 | **是（降级为页面级）** | 是 |
| 条款号变更 | 2 | 第十七条→第十八条、第五十四条→第五十五条 | **是** | **必查，见 §3** |
| 页面级引用（页面未入库） | 28 | 页面没变，但该页不在原 71 篇里，并入 45 篇后才可检索 | 否（数据侧） | — |
| **合计** | **123** | = rebuilt 67 + needs_corpus_add 56 | | |

按条目看（每条取「最高影响」那一类，2+27+8+28+35 = 100）：

| 组 | 条目数 | 这些条目的引用总数 | id 清单 |
|---|---:|---:|---|
| **A 条款号修正**（建议 hold） | 2 | 4 | `s1-real-0015`、`s1-real-0037` |
| **B 页面替代**（法规→问答页） | 27 | 41（其中页面替代 38） | `s1-prop-0002/0005/0008/0009/0012/0013/0015/0016/0021/0024/0025/0027`、`s1-real-0010/0031/0033/0034/0035/0043/0047/0048/0049/0058/0059/0060/0061/0062/0064` |
| **C 补条款号**（精确化） | 8 | 13 | `s1-real-0001/0003/0011/0032/0038/0051/0052/0053` |
| **D 页面待入库**（并入语料后即可检索） | 28 | 28 | `s1-prop-0001/0003/0004/0006/0007/0010/0011/0014/0017/0018/0019/0020/0022/0023/0026`、`s1-real-0055/0056/0057/0063/0065/0066/0067/0068/0069/0070/0071/0072/0073` |
| **E 仅写法归一** | 35 | 37 | 其余 35 条（含 `s1-real-0006/0013/0014` 这 3 条「不可回答」，见 §2） |

### 1.3 页面替代为什么是要盯的风险

38 条页面替代里，**27 条的替代页面正是本轮补的 45 篇之一**，11 条是原语料里已有的问答页。
这带来一个口径问题：问答页的标题往往就是**问题原文**，检索侧极易命中「自答页」，
r_citation 会变好看，但**不再是「引到法规原文」的证据**。

- 这类引用在 `gold_rebuild_v2.notes` 里都留了「待复核」字样；
- `citation-evidence.jsonl` 的 `page_substitute=true` 可一键筛出；
- 并入语料**不会**把它们退回法规原文 —— 语料补齐只解决「可检索」，不解决「引的是页面还是条款」。

### 1.4 复核命令

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\s3-eval
# 按分类看条数
python -c "import json,collections;rows=[json.loads(l) for l in open('_wp11_merge/versions/citation-diff.jsonl',encoding='utf-8')];print(collections.Counter(r['class'] for r in rows));print(collections.Counter(r['id'] for r in rows if r['page_substitute']))"
# 只看被替代成页面的 38 条
python -c "import json;[print(r['id'],r['idx'],r['old'],'->',r['new_cite']) for r in (json.loads(l) for l in open('_wp11_merge/versions/citation-diff.jsonl',encoding='utf-8')) if r['page_substitute']]"
```

---

## 2. 5 条「不可回答」改标的影响

### 2.1 这 5 条是谁、问题在哪

集内 `sub_scenario=不可回答` 的条目共 5 条（3 条原有 + 2 条候选）：

| id | query | 金标答案里的「材料外具体值」 | 判定 |
|---|---|---|---|
| `s1-real-0006` | 女性生产线操作员满50岁能不能办理退休？ | 具体年月 1976年9月、2027年8月 | 金标给了确定结论 |
| `s1-real-0013` | 怎样办理出国护照？ | 7个工作日、120元、18元 | 金标给了办证时限与费用 |
| `s1-real-0014` | 档案转移/查询 | 固话 0716－8817717 | 金标给了本地经办电话 |
| `s1-prop-0002` | 无房证明在哪里开？ | 固话 0716－8221268、0716－4126808 | 金标给了网点电话 |
| `s1-prop-0010` | 2024年医保缴费方式是什么？ | （无数字，全是入口路径） | 金标给了操作路径 |

矛盾点很硬：`score_s1_eval_v2.py:704` 的 `refusal_shape_ok` 要求**不给材料外具体数字/时限/费用**，
而这 5 条的金标答案本身就写着这些具体值。**标注与金标互斥**，不可能同时成立。

### 2.2 指标面影响

`score_s1_eval_v2.py:761` 用 `is_unans = "不可" in sub_scenario` 分流（行号按当前工作副本；
该文件本轮被外部任务改写过，见 `MERGE-READY-REPORT.md` §4.2）：

| 指标 | 现在（5 条计为不可答） | 改标后（计为部分可答） |
|---|---|---|
| r_citation 分母 | 95 | **100** |
| 拒答分母 / 拒答正确率 | 5 / 1÷5 = 20%（不成立） | **0 / 无定义** |
| 可答侧假拒（该答却推脱） | 7/95 = 7.4% | ≈7/100 = 7.0%（估；取决于这 5 条是否出现「明确推脱」，见 `refusal_dodge`） |
| S1 对外口径 | 「不编造 + 拒答」双弱口径 | 只剩「不编造」；拒答需另建集 |

**最痛的后果**：WP7 报告里那条「拒答正确率 1/5 = 20%，判不成立」会被抽掉分母。
这不是变好看——是**这条结论再也无法复现**。要么保留 5 条标注（承认与金标互斥），
要么改标并把拒答集按 WP7 建议扩到 ≥30 条。**两条路都要 lead 拍板，本轮只出建议。**

### 2.3 建议（未执行，`applied=false`）

- **方案 A（本包推荐）**：`sub_scenario: 不可回答 → 部分可答`，同时在 scorer 侧把「本地经办细节」
  从「必须拒」改成「可给但需给核实路径」。
- **方案 B**：保留「不可回答」，但把 5 条 `gold_answer` 改写成「核实路径式」答复 —— 代价是
  与 `required_citations_v2` 的逐字 quote 冲突，要连金标正文一起重写。

明细：`versions/proposed_changes.jsonl` 中 `kind=unanswerable_label` 的 5 条（PC-001～PC-005），
含 `ops`（可直接套用的字段级变更）、`evidence`、`impact`、`alternative`。

---

## 3. 2 条条款号修正的影响 —— 建议不并入

### 3.1 事实

| change | id | 原条款 | v2 改成 | 依据（正文逐字命中） |
|---|---|---|---|---|
| PC-006 | `s1-real-0015` | 荆政规〔2017〕4号 #第十七条 | 第十八条 | 语料 `reg-019` 第十八条 = 「职工医保实行累计缴费年限制度」，与金标答案贴 |
| PC-007 | `s1-real-0037` | 土地管理法 #第五十四条 | 第五十五条 | 语料 `reg-002` 第五十五条 = 「缴纳土地使用权出让金等土地有偿使用费」 |

### 3.2 为什么不建议直接并入

两条都有**反向证据**，且是金标自己写的：

1. `s1-real-0037` 的金标正文：「**《土地管理法》第五十四条、第五十五条**明确规定，建设单位使用国有土地，
   应当以出让等有偿使用方式取得……」；`forbidden_claims[2]` = 「把条文号写错（原文引第五十四条、第五十五条）」。
   v2 把第五十四条改成第五十五条 = **与金标正文和禁令同时冲突**。
2. `s1-real-0015` 的金标正文：「……依据《荆州市职工基本医疗保险实施办法》(荆政规〔2017〕4号)
   **第十七条和第十八条**规定执行：『第十七条 …… 第十八条 ……』」，并整段引用了两条原文。
   语料 `reg-019` 的条号编排与该金标所引版本不一致（语料第十七条是「灵活就业参保人员集中缴费期」，
   与金标引的「第十七条 累计缴费年限制度」不同）—— 这说明是**版本/条号编排差异**，不是「写错」。
   靠 quote 分高低改号，会把「版本差异」误判成「引用错误」。

### 3.3 副作用（哪怕强行改）

改完两条各自出现 **2 条完全相同的引用串**（`s1-real-0015` 两条都是「第十八条」，
`s1-real-0037` 两条都是「第五十五条」）。整体引用条数 **123 → 121**，
`duplicate_citation` 类统计虚高但 r_citation（集合语义）不受益。已在
`proposed_changes.jsonl` 里单列 PC-008 / PC-009 兜底（`kind=duplicate_citation`）。

**结论**：PC-006 / PC-007 建议 `hold`（`risk=high`），由人工对着**所引版本的原文**裁定；
裁定前 v1.1 保留 v2 原样，不改不删。

### 3.4 复核命令

```powershell
python -c "import json;d={json.loads(l)['doc_id']:json.loads(l) for l in open('_cache/s1kb/corpus.jsonl',encoding='utf-8')};t=d['reg-002']['text'];i=t.find('第五十四条');print(t[i:i+260])"
python -c "import json;[print(p['change_id'],p['id'],p['recommendation'],p['risk']) for p in (json.loads(l) for l in open('_wp11_merge/versions/proposed_changes.jsonl',encoding='utf-8')) if p['kind']!='unanswerable_label']"
```

---

## 4. 语料并入：索引必须重建，命令与耗时

### 4.1 规模

| 项 | 原 71 篇 | 新增 45 篇 | v1.1 合计 |
|---|---:|---:|---:|
| 文档 | 71 | 45 | **116** |
| 字符 | 382 068 | 46 779 | **428 847** |
| 块（chunk） | 2 241 | 160 | **2 401** |
| token（实测） | 285 047 | — | **318 758** |

块数不是估的：`plan_index.py` 用 `build_corpus` 的同一套切块器现算，逐篇与
`_wp10_index/index/_build_stats.json` 的 `chunks_added_by_doc` 一致，160 块正文与
`chunks-combined.jsonl` 逐块相同（差异 0）。

### 4.2 必须重建，因为旧索引里没有这 45 篇

`_cache/s1kb/lightrag` 只覆盖 71 篇 / 2 241 块。不重建，则 56 条 `needs_corpus_add` 引用
**检索不到**（这正是 WP10 召回对比里 needs 档「文件@5 = 0」的原因）。

### 4.3 命令

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\s3-eval

# 0) 先看计划（不建索引、不占 GPU，几秒）
python _wp11_merge\plan_index.py --strict

# 1) 重建索引：读原 71 篇 + 补 45 篇 → _wp10_index/index/lightrag
#    只写 _wp10_index/index/，不碰 _cache/s1kb/lightrag（原索引）
python _wp10_index\build_index.py

# 2) 让 corpus-v1.1 成为唯一语料源（可选，需改一处常量）
#    把 _wp10_index/build_index.py 的 KB 指向 _wp11_merge\corpus-v1.1，切块口径不变
#    本包不改该脚本；不改进则等价的 71+45 由 build_index.py 自己拼
```

### 4.4 预计耗时（实测基线，非估算）

| 阶段 | 实测 | 来源 |
|---|---|---|
| 索引重建（116 篇 / 2 401 块，CPU bge-small-zh-v1.5 512d，vector-only） | **94.4 s**（其中向量化 94.3 s） | `_wp10_index/index/_build_stats.json` |
| 对照：71 篇 / 2 241 块 | 97.7 s | `_wp10_index/index-old/lightrag/_build_stats.json` |
| 加 bge 模型冷加载（首次） | +10–20 s | 同上两份 stats 均不含加载 |
| **端到端** | **约 105–115 s** | 合计 |
| 召回验证（单索引，含加载 bge） | 20–30 s | `_wp10_index/INDEX-EXPAND-REPORT.md` §复核 |

`calls_llm=0`、`mode=vector_only`：**不调 LLM、不用 GPU**。

### 4.5 并入后的预期收益（既有实测，可直接引用）

`_wp10_index/verify/compare.md`（新旧索引同一批 100 条查询的对比）：

| 档 | n | 文件@1 | 文件@3 | 文件@5 | 切片@5 |
|---|---:|---|---|---|---|
| rebuilt | 53 | 39 → 39 | 53 → 53 | 53 → 53 | 49 → 49 |
| needs_corpus_add | 47 | 0 → **47** | 0 → **47** | 0 → **47** | 0 → **41** |

rebuilt 档**回退 0 条**；needs 档文件@5 从 0 直接到 47/47。
金标档位也随之翻转：**needs 47 → 0，rebuilt 53 → 100**（56 条待补引用全部落在 45 篇里，
其中 55 条标题精确相等、1 条为包含匹配；45 篇中有 43 篇被至少一条引用命中）。

---

## 5. 并入后需重跑哪些评测（清单）

按「是否必须先激活 v2 字段」分两组。

### A 组：数据侧变了，**不改代码**就要重跑

| # | 评测 | 命令 | 预计耗时 | 为什么必须重跑 |
|---|---|---|---:|---|
| A1 | 索引重建 | `python _wp10_index\build_index.py` | 95 s（端到端 105–115 s） | 45 篇不在旧索引里 |
| A2 | L1 检索召回（100 条） | `python _wp10_index\verify_recall.py --store _wp10_index\index\lightrag --tag v11` | 20–30 s | 语料从 71 → 116 篇，top-k 命中全变 |
| A3 | 新旧索引召回对比 | `python _wp10_index\compare_recall.py` | 秒级 | 生成新 compare；**注意它会覆盖 `_wp10_index/verify/compare.{json,md}`（历史产物）→ 先把 `_wp10_index\verify` 拷一份，或改脚本里的 `V` 常量** |
| A4 | S1 RAG 100 条答案 + 引用 | 生成：`python run_s1_rag_eval.py --arm lightrag --items-file _wp10_index/run-set/eval-100-v2-run.jsonl --out-root runs/s1-rag-v11`<br>评分：`python score_s1_eval_v2.py --items-file _wp10_index/run-set/eval-100-v2-run.jsonl --runs-root runs/s1-rag-v11 --out-prefix agent-score-s1-v11` | **≈ 7.2 min**（实测 100 条 `elapsed_s` 合计 432.3 s，均值 4.3 s/条）+ 评分秒级 | 检索证据变了 → 引用命中率必然变；不重跑就没有可比的数。**必须用 `--out-root` / `--out-prefix` 新名字，否则会覆盖 `runs/s1-rag-lightrag`、`agent-score-s1-v2.jsonl` 等历史产物** |
| A5 | 拒答 5 条 | 同 A4，加 `--ids s1-real-0006,s1-real-0013,s1-real-0014,s1-prop-0002,s1-prop-0010` | <1 min | 若采纳 §2 改标，这 5 条不再进拒答口径 |

### B 组：**必须先激活 v2 口径**（改 scorer/loader 或走派生 run-set），本轮不做

| # | 评测 | 前提 | 为什么 |
|---|---|---|---|
| B1 | r_citation（v2 引用串） | 派生 run-set（`_wp10_index/run-set/build_run_set.py`，把 `required_citations` 换成 v2 `cite`）或改 scorer 读 `required_citations_v2` | v1.1 只把 v2 放进新字段，scorer 默认不读 |
| B2 | 条款号级引用正确性 | 同 B1 + §3 裁定结果 | 2 条修正未定稿，现在评会把「待裁定」当「已定稿」 |
| B3 | 检索金标（rag gold v2） | 把 `s1-rag-gold-v2.jsonl` 接到 L1/召回脚本 | 36/53 条的 gold doc 集合变（122 → 67 个 doc 引用），旧 recall 分母不可比 |
| B4 | 拒答率 | 先按 WP7 建议把拒答集扩到 ≥30 条 | 改标后拒答分母为 0，n=5 本来就撑不起率值 |

### 重跑顺序（有依赖）

```
A1 索引 → A2 召回 → A3 对比 → A4 100 条答案 → A5 拒答子集
                          ↘（若决定激活）B1 → B2；B3 独立；B4 需先扩集
```

---

## 6. 需要 lead / 用户裁定的 4 件事

| # | 事项 | 本包给的默认处置 | 不裁定的后果 |
|---|---|---|---|
| 1 | 5 条「不可回答」改标（§2） | 保留原标注，只出建议（`applied=false`） | 标注与金标持续互斥；拒答口径无法解释 |
| 2 | 2 条条款号修正（§3） | `hold`，v1.1 保留 v2 原样 | 强行并入会与 `forbidden_claims` 直接冲突 |
| 3 | 38 条页面替代是否接受「引页面不引条款」（§1.3） | 只标注，不改 | r_citation 变好看但证据等级下降 |
| 4 | 是否激活 | **不激活**：不改默认路径、不改 loader、不改正式集 | —— |

---

## 7. 证据与复算

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\s3-eval

# 一键校验（S1 源基线 / S2 哈希 / S3 逐字保留 / S4 口径计数 / S5 rag gold / S6 建议未生效 / S7 语料 / S8 未激活 / S9 幂等）
python _wp11_merge\verify_merge.py

# 语料：dry-run / 并入 / 校验 / 回滚
python _wp11_merge\merge_corpus.py
python _wp11_merge\merge_corpus.py --apply
python _wp11_merge\merge_corpus.py --check
python _wp11_merge\merge_corpus.py --rollback

# 版本产物：重建（幂等）
python _wp11_merge\build_versions.py

# 索引重建计划 + 切块对齐
python _wp11_merge\plan_index.py --strict
```

| 证据 | 文件 |
|---|---|
| 源基线（14 frozen + 4 reference） | `_wp11_merge/sources.lock.json` |
| 版本产物清单 + 影响面统计 | `_wp11_merge/versions/versions-manifest.json` |
| 123 条引用逐条 old→new | `_wp11_merge/versions/citation-diff.jsonl` |
| 9 条建议变更（含 ops/evidence/impact） | `_wp11_merge/versions/proposed_changes.jsonl` |
| 校验报告 | `_wp11_merge/verify/VERIFY-REPORT.md`、`verify.json` |
| 全流程日志（dry-run→apply→check→幂等→rollback→再 apply） | `_wp11_merge/verify/0*.txt`、`1*.txt` |
