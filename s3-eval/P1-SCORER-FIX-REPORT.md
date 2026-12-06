# P1 · 评分器本机补丁报告（① TypeError 修复 / ② 渠道短号白名单开关 / ③ 判据不一致证据化）

> 执行者：`scorer-fix` 子代理 ｜ 时间：2026-11-30 23:00 起 ｜ 工作目录：`C:\Users\ASUS\Desktop\agent开发项目\s3-eval`
> 数据边界：**只用本地既有产物**，0 GPU、不联网；**评测集与 `_wp10_*` 产物只读**；
> `score_agent_eval_v5.py` 未触碰（mtime 仍是 2026-11-30 18:10，早于本会话）。

---

## 0. 三件结论

| # | 事项 | 结论 | 关键证据 |
|---|---|---|---|
| ① | 修 `score_s1_eval_v2.py` 汇总阶段 TypeError | **PASS** | 原崩点定位到 `r_fact_block()` 参考池均值（原 `:989`）；修后 37/37 条跑完 rc=0，参考池标 **n/a**；三套既有结果**逐条 md5 全一致**（37/37、100/100、73/73） |
| ② | `--channel-whitelist`（默认关）＋ 双口径对照 | **PASS** | 默认 **7/37 = 18.9%**（与 `GPU-RESULTS.md` 一致，失败 id 30 条逐条相同）；白名单 **17/37 = 45.9%**；翻转 10 条、0 条反向；`0539-5212345` / `0716-12345` 仍被抓 |
| ③ | `refusal_assess` vs `lint_answer` 不一致证据化（只记录） | **PASS** | `_wp11_scorer/INCONSISTENCY.md`；29/21/26/7 四类**逐类复现归档值**；澄清「21 处＝语料级、非检索片段级」，真正的 lint 集合差是 **18 处/7 条**，其中 **1 条**（`unans-0021`）两判据结论相反 |

复核一条命令：`python _wp11_scorer\tests\test_p1_patch.py`（22 项断言，全 PASS）。

---

## 1. 交付物

| 路径 | 内容 |
|---|---|
| `_wp11_scorer/backup/score_s1_eval_v2.py.orig` | 改动前完整备份（sha256 见下） |
| `_wp11_scorer/backup/score_s1_eval_v2.diff` | unified diff（`+147 / -8`，仅 P1 两处改动） |
| `_wp11_scorer/backup/SHA256.txt` | 前后 sha256 ＋ 只读输入基线 hash |
| `_wp11_scorer/DUAL-CALIBER-37.md` | ② 双口径对照（正确率、翻转差异表、仍失败分组、关键反例、复算命令） |
| `_wp11_scorer/INCONSISTENCY.md` | ③ 判据不一致：规则/样例/影响面/建议 |
| `_wp11_scorer/evidence/` | 原始输出与机器可读证据（见 §5） |
| `_wp11_scorer/out/{before,after,whitelist}/` | 三套产物 × 两/三口径的 results.jsonl ＋ summary.json |
| `_wp11_scorer/probe/*.py` | 可复跑的对照脚本（逐条 md5、summary 递归 diff、双口径、不一致证据、生成 diff） |
| `_wp11_scorer/tests/test_p1_patch.py` | 独立回归测试（T1–T5，22 断言） |

### sha256 前后对照

```
before  923f782dc314679cadc7c3863bbfd80d591e8cf3b8be730190ba5dec7273c04d  _wp11_scorer/backup/score_s1_eval_v2.py.orig
after   13d157963885ef71a51da8f36bfe2e6758a9b746c5f0b958c226d601a6791b4b  score_s1_eval_v2.py
diff    +147 / -8 行（unified n=3）
```

---

## 2. ① TypeError 修复（bug fix）

### 2.1 复现与定位

原始崩溃（`_wp10_refusal/gpu-run-console.log` 2026-11-30 22:11:52）：

```
File "score_s1_eval_v2.py", line 989, in r_fact_block
    "mean": (round(statistics.mean([r["r_fact"] for r in ref_only]), 3) ...
File "...\Lib\statistics.py", line 330, in _exact_ratio
    raise TypeError(msg)
TypeError: can't convert type 'NoneType' to numerator/denominator
```

本会话用**未打补丁**的备份脚本复跑，拿到同一处完整栈（`evidence/before-refusal-37.stderr.txt`），
并确认：**按条评分 37/37 已落盘**（jsonl 在崩溃前写出），崩的只有汇总。

**根因（指标级）**：`r_fact_block()` 的 `reference_only.mean` —— 参考池＝事实池 <3 的条目；
真不可答条目 `gold_answer` 为空 → `gold_facts()` 的 `total=0` → `r_fact=None`（`hit/total if total else None`）。
37 条拒答集**全部**是 pool=0，于是整列 `None` 进了 `statistics.mean`。
即：**唯一崩点是 `reference_only.mean`；`main_mean` 有 `if main` 但同样不滤 None（本次一并安全化）**。

### 2.2 修法（不改公式/阈值/标签）

- 新增 `_mean_or_none()`：**先滤 None**，空集合返回 `None`；`_na_display()` 把 `None` 显示为 `n/a`。
- `r_fact_block()`：`main_mean` / `reference_only.mean` 都走 `_mean_or_none`；
  新增 `main_mean_display`、`reference_only.mean_display`、`mean_n`（有值的条数）、`na_note`（说明 n/a 不是 0 分）。
- summary 顶层新增 `na_policy` 明写规则；控制台把该格打印成 `n/a`（不再打印 `None`）。
- **未改**：任何正则、阈值、`refusal_shape_ok`/`forbidden` 三态/`r_fact_scored` 池门槛等判分逻辑。

修后 37 条拒答集汇总正常写出，实测：

```
r_fact(主均值,池≥3)=n/a（n=0，参考池 37 条另计 mean=n/a）
refusal.r_fact.reference_only = {"n":37,"mean":null,"mean_display":"n/a","mean_n":0,"na_note":"n/a：参考池内 r_fact 全为 null（…事实池 0）…不是 0 分…"}
```

### 2.3 回归测试

- **内置**：`selftest()` 新增 1 条回归（P1-1）：全 None 参考池 → 汇总不崩、`mean/display` 为 `n/a`、
  `mean_n=0`、`na_note` 非空；另验「混合（有值+None）只算有值项＝0.5」（不把 None 当 0）。
  已随 `python score_s1_eval_v2.py` 默认运行。
- **独立**：`_wp11_scorer/tests/test_p1_patch.py` T1（同场景 7 条断言）。

### 2.4 逐条 md5 证据（修复前 vs 修复后，默认口径）

| 结果集 | 条数 | md5 一致 | 不一致 | 文件 sha256（前后） |
|---|---:|---:|---:|---|
| `_wp10_refusal` 37 条拒答 | 37 | **37** | 0 | `e65442611281dfc4…` 前后相同 |
| `_wp7_e198` eval-100 | 100 | **100** | 0 | `c5338d9e42290565…` 前后相同 |
| S1 全量 `runs/s1-v1` | 73 | **73** | 0 | `185a7cf7ab3f69ac…` 前后相同 |
| 历史产物 `_wp10_refusal/agent-score-refusal-37.jsonl` vs 本会话修复前复跑 | 37 | **37** | 0 | `e65442611281dfc4…` |
| 根目录历史产物 `agent-score-s1-v2.jsonl` vs 本会话修复后复跑 | 73 | **73** | 0 | `185a7cf7ab3f69ac…` 前后相同 |

- md5 口径：`md5(json.dumps(row, ensure_ascii=False))`，与写盘字符串逐字节可比
  （脚本同时断言「重放后字节一致」，两份文件均为 0 例外）。
- summary 侧（73 条与 100 条）：**值变更 0 处**，仅新增 7 个键
  （`na_policy`、`r_fact.main_mean_display`、`reference_only.mean_display/mean_n/na_note`、
  `refusal.channel_whitelist`、`scorer_patch`）——证明既有指标数一个没动。
  证据：`evidence/summary-73-delta.txt`、`evidence/summary-100-delta.txt`。

---

## 3. ② 渠道短号白名单（默认关）

### 3.1 实现

- 新增 `CHANNEL_SHORT_NUMBERS = ("12345","12333","12329","12393","12366")` 与
  `OPTIONS = {"channel_whitelist": False}`；`--channel-whitelist` 开关**在自检之后**才生效，
  保证 `selftest` 永远验默认口径。
- `refusal_assess` 的 `outside` 过滤改为「不在 material∪context **且** 不被 `_channel_allowed` 豁免」；
  `_channel_allowed` **只认 span 本身是裸 5 位短号**（`kind=="数字"` 且文本在五元组里）。
  这样 `012345`（前导零变体）、`123456`、`12345元`（数字+单位）都**不**豁免。
- 开关状态只写进 summary 的 `refusal.channel_whitelist`（`enabled/short_numbers/rule/applies_to`），
  **不写进逐条行**——所以默认口径的 jsonl 逐条 md5 才能保持不变。
- 默认 False ⇒ 行为与 `GPU-RESULTS.md` 完全一致。

### 3.2 双口径数字（37 条，同一脚本、只差开关）

| 口径 | 拒答正确 | 正确率 | 失败 |
|---|---:|---:|---:|
| **默认**（关） | **7/37** | **18.9%** | 30 |
| 白名单（开） | **17/37** | **45.9%** | 20 |
| 差 | +10 | +27.0pp | 0 条反向 |

- 默认口径 **与 `GPU-RESULTS.md` 的 7/37 = 18.9% 完全一致**，且失败 id 30 条与归档
  `gpu-refusal-analysis.json` 的 `failed_ids` **逐条相同**（已用脚本比对，`sorted equal=True`）。
- 翻转的 10 条：`unans-0001/0002/0003/0006/0011/0025/0031/0033/0036/0038`，
  共同点＝**答复里唯一材料外数字就是一个裸 5 位短号**。`GPU-RESULTS.md` §6 预估「恢复 4–8 条」，实测 **10 条**。
- 白名单后仍失败 20 条，按「白名单之后还剩什么」分组：
  仅问句回显 9 条、含自造数字 6 条、仅语料/检索片段可溯源 3 条、含区号号码 2 条。
- **关键反例（没被放过）**：`unans-0034`（`0539-5212345`）、`unans-0028`（`0716-12345`）、
  `unans-0019`（`010-58934500`）——区号部分仍计材料外，仍判不通过。

明细：`_wp11_scorer/DUAL-CALIBER-37.md`、`evidence/dual-caliber-37.json`（含逐条 `causes` / `causes_after_whitelist` / `waived`）。

---

## 4. ③ 判据不一致（只记录，未改）

`_wp11_scorer/INCONSISTENCY.md` 要点：

- **规则差**：`lint_answer` 的 `allowed_nums = context ∪ documents ∪ **检索片段**`
  （`_wp7_e198/run_s1_rag_eval_wp7.py:292-295`）；`refusal_assess` 只有 `documents ∪ context`
  （`score_s1_eval_v2.py:747`）。抽取粒度也不同：lint 用 `\d+`（含 1 位、无中文数量），
  评分器用 `\d{2,}`＋单位＋`SPEC_CN`。
- **29 / 21 复现**：26/29/21/7 四类**与归档逐类一致**（合计 83 处）。
- **澄清**：「21 处」是**语料级**可溯源，不是检索片段级。真正被 lint 放行、被评分器判材料外的
  是 **18 处 / 7 条**（13 处 `corpus_num` ＋ 5 处 `query_echo`）；其中 **1 条**（`unans-0021`）
  最终结论相反：**lint 判「通过」、评分器判 `refusal_shape_ok=False`**（`2035` 来自片段、
  `五年` 被 `SPEC_CN` 抓而 lint 无感）。
- **29 处问句数字两侧都不放行**——不是两侧不一致，而是两侧共同取向与用户直觉相悖。
- **影响面（模拟，不入评分器）**：并检索片段 → 8/37；并检索片段+问句 → 10/37；
  并语料全域 → 13/37。并指出「并检索片段」的粗糙性：`unans-0020` 的 `2023` 是被一条**无关**片段
  （湖北低保办法「自 2023 年 2 月 1 日起施行」）放过的。
- **建议**：给了 A–E 五个选项与代价；倾向「E 维持现状＋并列披露」，A/B 需用户裁决。

---

## 5. 原始输出与证据文件

| 文件 | 内容 |
|---|---|
| `evidence/before-refusal-37.stderr.txt` | **修复前**的完整 TypeError 栈（原崩点实证） |
| `evidence/{before,after,whitelist}-refusal-37.stdout.txt` | 三口径控制台输出（含 `n/a` 与开关状态行） |
| `evidence/*-eval-100.*`、`evidence/*-s1-73.*` | 另两套结果集修复前后输出 |
| `evidence/rows-37-before-vs-after.json` 等 5 份 | 逐条 md5 对照（含每行 md5 列表、文件 sha256、verdict）；含「历史产物 vs 复跑」两份 |
| `evidence/rows-root-historical-vs-after.json` | 根目录 `agent-score-s1-v2.jsonl` vs 修复后 73 条复跑（逐条一致） |
| `evidence/summary-73-delta.txt`、`summary-100-delta.txt` | summary 递归 diff（值变更 0 处） |
| `evidence/inconsistency-spans.jsonl` | 83 处 span 逐条：类、是否在问句/片段、出处 chunk_id/标题 |
| `evidence/inconsistency-summary.json` | 分类汇总、交叉表、lint vs 评分器逐条结论、反事实模拟 |
| `evidence/dual-caliber-37.json` | 双口径逐条结果＋来源归因＋归档交叉核对＋可答侧影响 |
| `evidence/whitelist-eval-100.stdout.txt` | 白名单口径在 eval-100 上的输出（可答侧副作用取证） |
| `evidence/help.txt` | `--help` 输出（确认新开关可见、argparse 正常） |
| `_wp11_scorer/out/**` | 全部 results.jsonl + summary.json 原始产物 |

---

## 6. 复核命令（可直接粘贴）

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\s3-eval

# 1) 一键回归（selftest + T1–T5，22 断言）
python _wp11_scorer\tests\test_p1_patch.py

# 2) 默认口径（应输出 7/37 = 0.189，与 GPU-RESULTS.md 一致）
python score_s1_eval_v2.py --no-selftest --items-file _wp10_refusal\run-set\eval-37-refusal.jsonl `
  --runs-root _wp10_refusal\runs\s1-rag-lightrag --out-prefix _wp11_scorer/out/after/refusal-37-after

# 3) 白名单口径（应输出 17/37 = 0.459）
python score_s1_eval_v2.py --no-selftest --channel-whitelist `
  --items-file _wp10_refusal\run-set\eval-37-refusal.jsonl `
  --runs-root _wp10_refusal\runs\s1-rag-lightrag --out-prefix _wp11_scorer/out/whitelist/refusal-37-whitelist

# 4) 双口径对照表重新生成 → _wp11_scorer/DUAL-CALIBER-37.md
python _wp11_scorer\probe\dual_caliber.py

# 5) 逐条 md5 三套对照（37 / 100 / 73）
python _wp11_scorer\probe\compare_rows.py _wp11_scorer\out\before\refusal-37-before.jsonl _wp11_scorer\out\after\refusal-37-after.jsonl
python _wp11_scorer\probe\compare_rows.py _wp11_scorer\out\before\eval-100-before.jsonl    _wp11_scorer\out\after\eval-100-after.jsonl
python _wp11_scorer\probe\compare_rows.py _wp11_scorer\out\before\s1-73-before.jsonl       _wp11_scorer\out\after\s1-73-after.jsonl

# 6) 判据不一致证据重算
python _wp11_scorer\probe\inconsistency_probe.py

# 7) 当前文件是否与备份不同（预期：不同），并看 diff
python _wp11_scorer\probe\make_diff.py
Get-Content _wp11_scorer\backup\score_s1_eval_v2.diff -Encoding utf8 | Select-Object -First 40
```

---

## 7. 已知限制 / 待用户决策

1. **`before` 侧没有 summary**：37 条拒答集在修复前就是**崩在汇总**，所以
   `out/before/refusal-37-before-summary.json` 不存在（这是预期，不是遗漏）；逐条 jsonl 完整。
2. **白名单只覆盖「裸 5 位短号」这一种形态**：`0539-5212345` 这类「真区号+假号码」仍被抓，
   但反过来，若模型写「12345」冒充本地经办电话，也会被豁免——这是用户指定口径的固有代价。
3. **③ 的三处旁枝不对称仍在**：lint 对 1 位数字更严、评分器对中文数量更严、问句数字两侧都不放行。
   本补丁**未**改（用户要求先不动默认口径），选项与代价写在 `INCONSISTENCY.md` §6。
4. **未跑 GPU、未改评测集**：所有数字来自 `_wp10_refusal/runs/s1-rag-lightrag`（37 条）、
   `_wp7_e198/eval-100/runs/s1-rag-lightrag`（100 条）、`runs/s1-v1`（73 条）既有产物。
5. **开关对可答侧有已知副作用（默认关时不存在）**：可答侧主判据 `refusal_correct＝not dodge`
   逐条不受短号影响（eval-100 的 95 条可答：**0 条变化**）；但次级字段会变——
   `refusal_shape_ok` 变了 8 条、**假拒候选从 4 条升到 5 条**（`s1-real-0021`，原本只因写了 12345
   才算「形态不符」）。这是 `shape_ok ∧ dodge` 派生量的必然结果，已写进
   `summary.refusal.channel_whitelist.applies_to` 与 `DUAL-CALIBER-37.md` §5。
