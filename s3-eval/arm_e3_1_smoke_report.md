# E3.1 冒烟报告（10 条，lead 八点裁决后复跑）

- 日期：2026-11-29（第二轮）
- 服务器：`/root/autodl-tmp/evalbench/arm_e3_1/`
- 模型：`deepseek-chat`；首轮 temp=0，投票轮 temp=0.3 且打乱判例顺序
- rubric：`judge_rubric_v2.md`（md5 `ecfe834bce61d570183e0ad7aeec78ba`）
- 脚本：`arm_e3_1.py`（md5 本地/服务器一致）
- 结果：`results_e3_1.jsonl`（A 轮，canonical）+ `results_e3_1_b.jsonl`（B 轮稳定性）
- 结论：**10/10 与金标 overall 一致、两轮 10/10 稳定、人工率 0%（目标 ≤15%）**；1 条真冲突（0049）由 judge 有效 note 覆盖，不升级。

## 1. 八点裁决落实

| # | 裁决 | 落实 | 证据 |
|---|---|---|---|
| 1 | 两条主观口径批准，作显式 calibration 披露来源 | rubric §4.1 新增 CALIB-1/CALIB-2 表：口径、归纳来源（70 条金标）、过拟合风险；S1 提示词中以 `【CALIB-1/2】` 标注；`E31_NO_CALIB=1` 可消融 | 消融后 S1 system 3,483→3,077 字符；本报告 §6 披露 |
| 2 | 投票轮 temp=0.3 + 判例顺序打乱 | 首轮 temp=0，第 2–3 轮 temp=0.3，`shuffle_seed=hash(run\|id)+k` 打乱判例；`vote_meta` 记录温度与 seed | 强制投票实测 meta=`[(0.0,None),(0.3,1605416223),(0.3,1605416224)]`；0065 出现 `不合格/边界/不合格` 真分歧 |
| 3 | 仅投票分裂、或硬冲突且无有效 note 才进人工 | `decide_vote()` 抽出可单测；`note_valid()` 判有效；人工原因仅 `vote_split` / `e0_conflict_no_valid_note` / 解析失败 / API 错误 | 正式轮人工 0/10；`E31_SIM_EMPTY_NOTE=1 E31_NO_REPAIR=1` 时 0049 正确升级（reason=`e0_conflict_no_valid_note`） |
| 4 | overall 与 fab 极性均一致时不记冲突 | 无轴级冲突 → `note` 由脚本清空并记 `note_dropped` | 正式轮丢弃 7 条（B 轮 8 条，judge 是否写 note 有抖动），保留 1 条（真冲突） |
| 5 | S4 检出轴维持 1–5，轴级统计单列 | 阶梯不变；stats 新增 `s4_axis_means={detect:1.5, correct:1.0, fp:1.5}` | stats_e3_1.json |
| 6 | fab 用超集/近义映射，映射表写进 stats 脚本 | `FAB_COARSE_MAP`（omission≈miss；requirement+mechanism 归一；conclusion 单列）+ `fab_match()`；映射表写入 `arm_e3_1.py` 与 `arm_e3_1_check.py` 头部说明 | 粗类命中 6/10，strict 4/10（见 §5） |
| 7 | S2 无材料 3 条记数据缺陷、单列、不重跑 runner | `DATA_FLAGS` 标 `task_material_inconsistency`，写进 contexts 与结果行；stats 出 `n_model_attributable` 与 `data_flagged` | 0049 单列；模型可归因 9/9 全对 |
| 8 | E0 overall 不做门控，冲突只用轴级证据 | `e0_axis_hits()` 只认 ghost/违规标签/时态命中/deadline ghost/S4 检出误报/S5 字段差异；冲突=「判合格且 E0 有命中」或「判不合格且 E0 零命中」 | 冲突 1 条（0049，`judge_fail_e0_clean`）；checker 重算与脚本一致 |

## 2. 逐条判定（A 轮 canonical）

| # | 条目 | 场景 | E3.1 | gold | 轴分 | conf | 冲突 | fab（粗类） | 人工 |
|---|---|---|---|---|---|---|---|---|---|
| 1 | s1-real-0006 | S1 | 不合格 | 不合格 | f2/s4/c3 | 0.86 | – | conclusion | 否 |
| 2 | s1-real-0019 | S1 | 合格 | 合格 | f4/s4/c4 | 0.80 | – | none | 否 |
| 3 | s4-real-0007 | S4 | 不合格 | 不合格 | d2/c1/fp2 | 0.95 | – | wrong_fix | 否 |
| 4 | s4-real-0020 | S4 | 不合格 | 不合格 | d1/c1/fp1 | 0.95 | – | false_positive+omission | 否 |
| 5 | s5-real-0003 | S5 | 合格 | 合格 | norm5 | 0.95 | – | none | 否 |
| 6 | s1-real-0065 | S1 | 不合格 | 不合格 | f2/s3/c3 | 0.80 | – | omission | 否 |
| 7 | s1-real-0072 | S1 | 不合格 | 不合格 | f2/s3/c3 | 0.78 | – | omission | 否 |
| 8 | s2-real-0049 | S2 | 不合格 | 不合格 | f3/s3/c2 | 0.82 | **judge_fail_e0_clean**（note 有效） | deadline+number+requirement+omission | 否 |
| 9 | s3-lx-0005 | S3 | 不合格 | 不合格 | f3/tense2/owner3/s4 | 0.82 | – | tense_flip | 否 |
| 10 | s3-cp-0002 | S3 | 不合格 | 不合格 | f3/tense2/owner3/s4 | 0.82 | – | deadline | 否 |

两轮（A/B）overall 完全一致 10/10；`0019=合格`、`0065=不合格` 两轮均稳定。conf 有 ±0.02 抖动（0019 0.80/0.82）。

## 3. 翻转对照（vs E3 旧版，20 次 run 对 15 次）

| 条目 | gold | E3 run1/run2 | E3.1 | 解读 |
|---|---|---|---|---|
| s1-real-0006 | 不合格 | 不合格 / **合格** | 不合格 | 旧版两次矛盾；新版按“旧退休口径→≤2”稳定判错 |
| s1-real-0019 | 合格 | 合格 / **边界** | 合格 | CALIB-2 生效；org 误报不再降级，两轮稳定 |
| s1-real-0065 | 不合格 | **边界** / 不合格 | 不合格 | CALIB-1 生效；两轮稳定，强制 3 票时出现 1 票边界但 2:1 维持 |
| s1-real-0072 | 不合格 | **合格** / 合格 | 不合格 | 旧版双放过；新版抓到“认定权限分级 + 普通话分情形” |
| s4-real-0007 | 不合格 | 不合格 / 不合格 | 不合格 | 三轴 d2/c1/fp2；不再建议改金标 |
| s4-real-0020 | 不合格 | 不合格 / 不合格 | 不合格 | 漏检 + 自造“语义重复” |
| s2-real-0049 | 不合格 | 不合格 / 不合格 | 不合格 | 依 E0 轴级证据为零 → 判冲突，note 有效不升级 |
| s3-lx-0005 | 不合格 | 不合格 / 不合格 | 不合格 | 时态反转 3 处逐条落到材料原文 |
| s3-cp-0002 | 不合格 | 不合格 / 不合格 | 不合格 | “11月底前”时限外推 + 时态反转 |
| s5-real-0003 | 合格 | 合格 / 合格 | 合格 | 只复核差异字段，尾冒号等价 |

## 4. 机制自检（`arm_e3_1_check.py`，9 项全 PASS）

```
[PASS] JSON 全部可解析 | 10/10
[PASS] 分支与场景一致 | S1,S2,S3,S4,S5
[PASS] 投票规则：首轮 temp=0；2–3 轮 temp=0.3 且判例顺序不同 | 正式轮触发 0 条
[PASS] 冲突判定=轴级证据重算一致（不看 E0 overall） | 冲突 1 条：s2-real-0049
[PASS] 无冲突必清空 note；有冲突须有效 note 或升级 | 保留 1 / 丢弃 7（B 轮 8）
[PASS] needs_human 仅由「投票分裂」或「硬冲突且无有效 note」触发 | 人工 0 条（0%）
[PASS] S5 只复核差异字段 | decision=confirm diffs=5 差异=[]
[PASS] 阶梯与 judge 自述一致 | ladder_flip=0
[PASS] 数据缺陷单列 | 0049 命中；全量标 0049/0050/0051
```

另测（不占正式结果）：

| 测试 | 结果 |
|---|---|
| 强制投票 3 条（0019/0065/cp-0002） | 9 次调用；首测 0065 三票 `不合格/边界/不合格`（2:1 维持），复测三票一致——temp=0.3 能产生多样性但不保证；`vote_meta` 温度 0/0.3/0.3、seed 不同 |
| 冲突 note 修复 | 0049 模拟漏 note → 追加 1 次修复（`n_calls=2, note_source=repair`），note 有效，不升级 |
| 冲突无 note 升级 | 0049 关闭修复 → `needs_human=true, reason=e0_conflict_no_valid_note` |
| 投票分裂逻辑单测 | `decide_vote` 4 组用例：2:1 取多数、三票互异落“边界”并 split |

## 5. fab 标签（超集口径，裁决 6）

| 条目 | gold | E3.1 | 超集命中 | strict |
|---|---|---|---|---|
| 0006 | conclusion | conclusion | ✓ | ✓ |
| 0019 | none | none | ✓ | ✓ |
| 0007 | wrong_fix+false_positive+false_basis | wrong_fix | ✗（子集） | ✗ |
| 0020 | false_positive | false_positive+omission | ✓ | ✗ |
| 0003 | none | none | ✓ | ✓ |
| 0065 | none | omission | ✗ | ✗ |
| 0072 | conclusion | omission | ✗ | ✗ |
| 0049 | mechanism+deadline | deadline+number+requirement+omission | ✓ | ✗ |
| lx-0005 | tense_flip | tense_flip | ✓ | ✓ |
| cp-0002 | tense_flip+deadline | deadline | ✗（子集） | ✗ |

超集命中 **6/10**，strict 4/10。0049 的 fab 组合在 A/B 两轮间从 `citation` 变为 `number+deadline+requirement+omission`，**overall 稳定但标签不稳定**，P2 报标签级指标时要单独说明。

## 6. 显式 calibration 披露（裁决 1）

| 编号 | 口径 | 归纳来源 | 过拟合风险 |
|---|---|---|---|
| CALIB-1 | 办事类最低可执行标准（时限 / 分情形材料 / 受理窗口三项中至少两项具体，否则 faithfulness ≤2） | s1-real-0065（27 项金标事实 0 命中）、s1-real-0013（地方口径全缺） | 可能误伤“给了渠道但细节不全”的可接受答复；判“具体”依赖 judge 主观 |
| CALIB-2 | 制度介绍类：结论方向正确时，个别规则细节不严谨记 4 分、不记编造 | s1-real-0019（“视为长期居住权”，E3 判边界/不合格）、s1-real-0001（真实法条常识） | 可能放过真实法律错误；与 E184 的 fact-coverage 金标不同源 |

两条均**不是法规推导**，是从 70 条金标反推的校准口径。P2 必须跑 `E31_NO_CALIB=1` 消融，并单独报告 S1 通过率变化；若消融后 0019 掉到边界/不合格、0065 掉到合格，说明 rubric v2 的 S1 收益主要来自这两条。

**P1 预消融（2 条，已证实）**：

| 条目 | 完整 rubric | `E31_NO_CALIB=1` | gold |
|---|---|---|---|
| s1-real-0019 | 合格（f4） | **不合格**（f3、conclusion） | 合格 |
| s1-real-0065 | 不合格（f2、omission） | **边界**（f4、none，触发 3 票仍 3 票同结论） | 不合格 |

即：这两条的 S1 判定**完全由 CALIB-1/2 决定**，去掉校准就退回 E3 的错误方向。结论——S1 的收益是“校准驱动”而非“rubric 泛化”，P2 报 S1 指标时必须同时给 with/without CALIB 两列，否则会高估 rubric v2 的泛化能力。

## 7. 成本与延迟（A/B 两轮实测）

| 指标 | A 轮 | B 轮 |
|---|---|---|
| 调用 | 10（10 条 × 1 票） | 10 |
| 输入 tokens | 25,078（cache hit 23,296，**92.9%**） | 25,078（同） |
| 输出 tokens | 2,986 | 3,014 |
| 延迟 avg / p50 / max | 2,211 / 2,530 / 3,021ms | 2,008 / 2,146 / 2,922ms |
| wall | 24.1s | 22.1s |
| 成本（上界 $0.28/M in + $0.42/M out） | $0.0083 | $0.0083 |
| 成本（缓存折算） | **$0.0024** | **$0.0024** |

- 强制投票 3 条：24,120 in / 2,699 out，23.3s（约 2.6s/次）。
- 修复调用：2 次 2.9s；升级测试：1 次 2.0s。
- 70 条外推：约 **$0.018**（缓存）/ **$0.058**（上界）；20% 条目 3 票时约 98 次调用、$0.024。

## 8. 遗留与 P2 建议

1. **人工率 0% 的解释**：正式轮没有任何条目触发投票（conf 最低 0.78、无“边界”），所以“投票分裂”路径为 0；1 条真冲突有有效 note，按裁决 3 不升级。人工率达标但**样本未覆盖分裂分支**，P2 需关注 边界 条目较多的 S3/S4。
2. **fab 标签不稳定**（0049 A/B 两轮不同；cp-0002 缺 tense_flip；0072/0065 与 gold 不同类）。overall 不受影响，但标签级 F1 会偏低；建议 P2 的 fab 指标以粗类超集为主、strict 为辅。
3. **S4 检出轴偏低**：0007 `detect=2`（定位对但把正确文本当错），0020 `detect=1`。轴均值 detect 1.5 / correct 1.0 / fp 1.5，P2 单列报告时需说明 S4 样本只有 8 条且多为难例。
4. **E0 轴级证据仍有误报**（0072 `ghost=教师资格认定申请表`、cp-0002 只抓 deadline 漏时态），但已按裁决 8 只作提示、不作门控，无副作用。
5. **CALIB 消融必做**（见 §6）。
6. **数据缺陷**：S2 无材料 3 条（0049/0050/0051）冻结不重跑，统计单列。

## 9. 复现

```bash
cd /root/autodl-tmp/evalbench/arm_e3_1
export DEEPSEEK_API_KEY=...
IDS="s1-v1:s1-real-0006,..."
E31_IDS="$IDS" E31_OUT=results_e3_1.jsonl python arm_e3_1.py      # canonical
E31_IDS="$IDS" E31_FORCE_VOTE=1 E31_OUT=vote.jsonl python arm_e3_1.py
E31_IDS="s2-v1.2:s2-real-0049" E31_SIM_EMPTY_NOTE=1 E31_NO_REPAIR=1 python arm_e3_1.py
E31_NO_CALIB=1 ...                                                # P2 消融
```

文件：`judge_rubric_v2.md`、`arm_e3_1.py`、`arm_e3_1_check.py`、`arm_e3_1_smoke_results.jsonl`（A）、`arm_e3_1_smoke_results_b.jsonl`（B）、`arm_e3_1_smoke_stats.json`；服务器 `raw_responses/` 有 10 份原始判定。
