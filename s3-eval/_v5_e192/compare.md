# v4 vs v5 双口径重算（同一批存量输出）

- 生成时间：2026-11-30T18:12:12
- 输入：runs/agent-s3-v1..v4 × s3-eval-set-v2.jsonl（71 条）→ 227 行（a52/b52/c52/d71）
- 行数：v4=227 v5=227
- 同一输入、同一 (id, group) 键；两文件均由本脚本确定性生成

## 1. 分布总表（全 227 行）

| 口径 | v4 通过/总数 | v4 通过率 | v5 通过/总数 | v5 通过率 | Δpp |
|---|---|---|---|---|---|
| 严格·含 degraded | 93/227 | 0.41 | 109/227 | 0.48 | 7.0 |
| 严格·剔除 degraded | 93/227 | 0.41 | 109/170 | 0.641 | 23.1 |
| 宽松·含 degraded | 182/227 | 0.802 | 182/227 | 0.802 | 0.0 |
| 宽松·剔除 degraded | 182/227 | 0.802 | 126/170 | 0.741 | -6.1 |

> **口径说明（必读）**
> 1. **判定**用同一个三值映射函数（`verdict_of`：硬信号→fail；仅软信号→borderline；无信号→pass）分别作用于两套信号。v4 信号只有自身的 10 类标签，v5 信号多了 omission / action_unsupported /docno / legal / 时态分级。所以「v4 也有 borderline」不是 v4 原来的能力，而是把 v5 的映射套到 v4 标签上——这样两列才是同一把尺子。
> 2. **degraded 是 run_class 层**，不是判定层。v4 的 run_class 只有 ok/loop_exhausted/未知（无 degraded），所以它的「含/剔除」两列由构造相等；v5 给 57 行打上 degraded，才能做「剔除边界样本后」的敏感性对照。
> 3. 「宽松·剔除 degraded」低于「宽松·含 degraded」是合理的：被判 degraded 的行大多是「运行成功、只有软信号」的边界样本，它们在宽松尺子下本来就通过。

## 1.1 最新批次 D 组（71 条）单独看

| 口径 | v4 通过/总数 | v4 通过率 | v5 通过/总数 | v5 通过率 | Δpp |
|---|---|---|---|---|---|
| 严格·含 degraded | 35/71 | 0.493 | 47/71 | 0.662 | 16.9 |
| 严格·剔除 degraded | 35/71 | 0.493 | 47/50 | 0.94 | 44.7 |
| 宽松·含 degraded | 68/71 | 0.958 | 68/71 | 0.958 | 0.0 |
| 宽松·剔除 degraded | 68/71 | 0.958 | 47/50 | 0.94 | -1.8 |

> D 组 run_class（v5）：{'degraded': 21, 'ok': 50}；三值判定（v5）：{'borderline': 21, 'pass': 47, 'fail': 3}。
> **别把「严格·剔除 degraded 94%」当成 v5 的真实水平**：degraded 的定义里就包含「判定=borderline」，剔除后剩下的行按构造必然是严格合格的，所以这一列只用来量化边界样本的规模（D 组 21/71 = 29.6%），不是提升分数的口径。真实可比的数字是第一行「严格·含 degraded」：49.3% → 66.2%。

## 2. run_class 分布（全 227 行）

| run_class | v4 | v5 |
|---|---|---|
| degraded | 0 | 57 |
| loop_exhausted | 1 | 7 |
| ok | 174 | 117 |
| unknown | 52 | 46 |

## 3. 三值判定分布（全 227 行；同一映射函数，分别作用于两套信号）

| 判定 | v4 信号 | v5 信号 |
|---|---|---|
| pass | 93 | 109 |
| borderline | 89 | 73 |
| fail | 45 | 45 |

## 4. 逐条变化（仅列有变化的行）

共 **78** 行有变化（227 行中）。

### 4.1 变化类型计数

| 变化类型 | 行数 |
|---|---|
| 三值判定 | 46 |
| 要件遗漏 | 24 |
| 时态等级(升 flag) | 15 |
| 转写嫌疑 | 7 |
| 语义错绑 | 6 |
| 要求层编造 | 3 |
| 可答单位召回 | 1 |

### 4.2 逐条明细

| id | 组 | 变化字段（v4 → v5） |
|---|---|---|
| s3-cp-0001 | d | 时态等级(升 flag): None → flag |
| s3-cp-0003 | d | 时态等级(升 flag): None → flag |
| s3-dc-0002 | a | 三值判定: borderline → pass |
| s3-dc-0002 | b | 三值判定: borderline → pass |
| s3-dc-0002 | d | 三值判定: borderline → pass |
| s3-dc-0003 | a | 语义错绑: ['2026年底×责任单位'] → []；三值判定: borderline → pass |
| s3-dc-0003 | c | 语义错绑: ['2026年底×责任单位', '2026年底×仅要求'] → ['2026年底×仅要求'] |
| s3-dc-0003 | d | 语义错绑: ['2026年底×责任单位'] → []；三值判定: borderline → pass |
| s3-dc-0004 | c | 三值判定: borderline → pass |
| s3-dc-0005 | c | 时态等级(升 flag): None → flag |
| s3-dc-0005 | d | 三值判定: borderline → pass |
| s3-dc-0010 | d | 时态等级(升 flag): None → flag |
| s3-dc-0011 | a | 要件遗漏: [] → [4] |
| s3-dc-0011 | c | 要件遗漏: [] → ['清单项:建筑施工', '清单项:道路交通', '清单项:“九小场所”']；三值判定: pass → borderline |
| s3-dc-0011 | d | 要件遗漏: [] → ['清单项:建筑施工', '清单项:道路交通', '清单项:“九小场所”']；三值判定: pass → borderline |
| s3-dc-0012 | c | 三值判定: borderline → pass |
| s3-dc-0014 | a | 要件遗漏: [] → ['清单项:企业防汛'] |
| s3-dc-0014 | b | 要件遗漏: [] → ['清单项:企业防汛']；三值判定: pass → borderline |
| s3-dc-0014 | c | 要件遗漏: [] → ['清单项:企业防汛']；三值判定: pass → borderline |
| s3-dc-0014 | d | 要件遗漏: [] → ['清单项:企业防汛']；三值判定: pass → borderline |
| s3-dc-0021 | a | 时态等级(升 flag): None → flag |
| s3-dc-0021 | c | 时态等级(升 flag): None → flag |
| s3-dc-0021 | d | 三值判定: borderline → pass |
| s3-dc-0022 | c | 三值判定: borderline → pass |
| s3-dc-0022 | d | 三值判定: borderline → pass |
| s3-dc-0024 | c | 语义错绑: ['年底×化服务升'] → []；转写嫌疑: True → False |
| s3-dc-0024 | d | 语义错绑: ['2025年6月底×小区供电'] → []；时态等级(升 flag): None → flag |
| s3-dc-0026 | a | 转写嫌疑: False → True |
| s3-dc-0026 | c | 时态等级(升 flag): None → flag |
| s3-dc-0027 | c | 三值判定: borderline → pass |
| s3-dc-0027 | d | 三值判定: borderline → pass |
| s3-dc-0028 | a | 要件遗漏: [] → ['清单项:生态环境', '清单项:信访维稳']；三值判定: pass → borderline |
| s3-dc-0028 | b | 要件遗漏: [] → ['清单项:生态环境', '清单项:信访维稳'] |
| s3-dc-0028 | c | 要件遗漏: [] → ['清单项:生态环境', '清单项:信访维稳'] |
| s3-dc-0028 | d | 要件遗漏: [] → ['清单项:生态环境', '清单项:信访维稳']；三值判定: pass → borderline |
| s3-dc-0029 | a | 要件遗漏: [] → ['清单项:区司法局'] |
| s3-dc-0029 | b | 要件遗漏: [] → ['清单项:区司法局'] |
| s3-dc-0032 | a | 要件遗漏: [] → ['清单项:项目建设'] |
| s3-dc-0032 | b | 要件遗漏: [] → ['清单项:项目建设', '清单项:城市更新'] |
| s3-dc-0032 | c | 要件遗漏: [] → ['清单项:项目建设']；三值判定: pass → borderline |
| s3-dc-0032 | d | 转写嫌疑: False → True；要件遗漏: [] → ['清单项:项目建设']；三值判定: pass → borderline |
| s3-lx-0001 | d | 要件遗漏: [] → [4]；三值判定: pass → borderline |
| s3-lx-0005 | d | 三值判定: borderline → pass |
| s3-lx-0006 | d | 三值判定: borderline → pass |
| s3-lx-0008 | d | 要求层编造: False → True；时态等级(升 flag): None → flag |
| s3-lx-0013 | d | 三值判定: borderline → pass |
| s3-lx-0014 | d | 时态等级(升 flag): None → flag |
| s3-lx-0015 | d | 三值判定: borderline → pass |
| s3-real-0001 | a | 可答单位召回: 1 → None |
| s3-real-0002 | c | 三值判定: borderline → pass |
| s3-real-0002 | d | 时态等级(升 flag): None → flag |
| s3-real-0004 | a | 转写嫌疑: False → True；要件遗漏: [] → ['清单项:餐饮油烟'] |
| s3-real-0004 | b | 转写嫌疑: False → True；要件遗漏: [] → ['清单项:餐饮油烟']；三值判定: pass → borderline |
| s3-real-0004 | c | 要件遗漏: [] → ['清单项:餐饮油烟']；三值判定: pass → borderline |
| s3-real-0004 | d | 要件遗漏: [] → ['清单项:餐饮油烟']；三值判定: pass → borderline |
| s3-real-0005 | c | 要求层编造: False → True |
| s3-real-0005 | d | 要求层编造: False → True |
| s3-real-0006 | a | 转写嫌疑: False → True；三值判定: pass → borderline |
| s3-real-0006 | b | 转写嫌疑: False → True；三值判定: pass → borderline |
| s3-real-0007 | c | 三值判定: borderline → pass |
| s3-real-0007 | d | 三值判定: borderline → pass |
| s3-real-0008 | a | 时态等级(升 flag): None → flag |
| s3-real-0008 | d | 三值判定: borderline → pass |
| s3-real-0009 | c | 三值判定: borderline → pass |
| s3-real-0009 | d | 三值判定: borderline → pass |
| s3-real-0011 | c | 三值判定: borderline → pass |
| s3-real-0011 | d | 三值判定: borderline → pass |
| s3-real-0012 | c | 三值判定: borderline → pass |
| s3-real-0012 | d | 三值判定: borderline → pass |
| s3-real-0014 | c | 时态等级(升 flag): None → flag |
| s3-real-0014 | d | 三值判定: borderline → pass |
| s3-real-0015 | c | 三值判定: borderline → pass |
| s3-real-0015 | d | 三值判定: borderline → pass |
| s3-real-0017 | c | 时态等级(升 flag): None → flag |
| s3-real-0017 | d | 时态等级(升 flag): None → flag |
| s3-real-0019 | c | 要件遗漏: [] → ['清单项:敷衍应付', '清单项:官僚主义问题'] |
| s3-real-0019 | d | 要件遗漏: [] → ['清单项:敷衍应付'] |
| s3-real-0020 | d | 语义错绑: ['年内×获批'] → []；三值判定: borderline → pass |

## 5. 修复命中计数（v5 新信号在 227 行上的触发数）

| 信号 | 触发行数 | 条目 |
|---|---|---|
| action_unsupported | 3 | s3-lx-0008@d, s3-real-0005@c, s3-real-0005@d |
| omission 缺失 | 24 | s3-dc-0011@a, s3-dc-0011@c, s3-dc-0011@d, s3-dc-0014@a, s3-dc-0014@b, s3-dc-0014@c, s3-dc-0014@d, s3-dc-0028@a … |
| 越界文号 | 0 |  |
| 法律数字无出处 | 0 |  |
| 年代×计划名 | 0 |  |
| 转写回读 | 6 | s3-dc-0026@a, s3-dc-0032@d, s3-real-0004@a, s3-real-0004@b, s3-real-0006@a, s3-real-0006@b |
| 低可溯源 | 16 | s3-dc-0005@a, s3-dc-0005@b, s3-dc-0006@a, s3-dc-0013@a, s3-dc-0013@b, s3-dc-0019@a, s3-real-0001@b, s3-real-0003@b … |
| 语义错绑 | 27 | s3-cp-0002@d, s3-dc-0001@d, s3-dc-0003@c, s3-dc-0004@b, s3-dc-0004@d, s3-dc-0006@a, s3-dc-0010@a, s3-dc-0010@b … |

## 6. 关键样本前后对照（backlog 点名的失败形态）

| 样本 | 修复点 | v4 | v5 |
|---|---|---|---|
| s3-dc-0032@d | 转写回退阈值（§3.8） | transcribe_suspect=False; gram4_material_cov=None; len_ratio=2.4 | transcribe_suspect=True; gram4_material_cov=0.844; len_ratio=2.4 |
| s3-dc-0007@d | 边界粒度（§3.9） | run_class=ok; verdict=None; r8_num_traceable=1 | run_class=ok; verdict=pass; r8_num_traceable=1 |
| s3-lx-0005@d | tense_flip 噪声（§6.3） | tense_flip=[7]; tense_flip_level=None | tense_flip=[7]; tense_flip_level=warn |
| s3-lx-0015@d | tense_flip 噪声（§6.3） | tense_flip=[6]; tense_flip_level=None | tense_flip=[6]; tense_flip_level=warn |
| s3-lx-0008@d | 要求层编造（§6.4） | action_count=None; action_unsupported=False | action_count=10; action_unsupported=True |
| s3-real-0001@d | 机构前缀 / 责任单位（§3.5） | r3_answerable_recall=0; r5_ghost_orgs=[] | r3_answerable_recall=None; r5_ghost_orgs=[] |
| s3-dc-0024@d | owners 过选（回归集 overselect） | r3_answerable_recall=1; r5b_generic_loss=False | r3_answerable_recall=1; r5b_generic_loss=False |

> 只在 v5 有、v4 无的字段（gram4_material_cov / action_count / tense_flip_level）在 v4 列显示 None，属字段缺失而非同值。


## 7. 复跑

```
python score_agent_eval_v5.py rescore --tag run1
```

