# WP1 评分器 v5 实施报告（E192）

> 日期：2026-11-30 ｜ 交付：`score_agent_eval_v5.py`（新文件）+ `_v5_e192/` 全套证据
> 依据：`SCORER-IMPROVEMENT-BACKLOG.md` §3（E0 九条盲区）+ §6（E185 新增）
> 基线：`score_agent_eval_v4.py`（未改动）；历史产物一律只读（mtime+md5 断言 PASS）

---

## 0. 结论先行

| 验收项 | 结果 | 证据 |
|---|---|---|
| 14 条修复落到 v5 | **14/14 已实现**；其中 **6 条在 S3 存量上有数据可验**（FIX-06/08/09/10/11/12），**8 条无数据可验**（FIX-01/02/03/04/05/07/13/14，逐条说明见 §2） | §2 逐条表 |
| 回归集 27 条断言 | **27/27 PASS**（最新批次 D=`runs/agent-s3-v4`） | `_v5_e192/regression.txt` |
| 回归集非空转 | 同一 27 条断言打向 A 组（修复前批次）只有 **5/27** 通过 | 同上 §3 |
| v4/v5 双口径重算 | 227 行全部重算，**74 行**判定/字段发生变化 | `rescore_v4.jsonl` / `rescore_v5.jsonl` / `compare.md` |
| 最新批次 D 组 71 条（严格口径） | **35/71 → 47/71（+16.9pp）**；v5 边界 21 条、不合格 3 条 | `compare.md` §1.1 |
| 两跑一致 | `rescore_v4.jsonl` md5 `00745fd0…`、`rescore_v5.jsonl` md5 `a73c6aea…`，两跑逐字节相同 | `tworun.txt` |
| 反向测试（关修复必 FAIL） | **8/8 PASS**（8 条用例，其中 6 条用真实存量样本） | `mutation.txt` |
| 历史产物只读 | **PASS**：参与断言的 2017 个文件（s3-eval 历史产物 + `runs/**`）0 变化 | `mtimes.txt` |

**一句话**：v5 把 backlog 的 9 条 E0 盲区 + 5 条 E185 新增做成可开关的确定性规则；在最新批次上严格口径从 49.3% 升到 66.2%（主要来自误报抑制），回归集与双跑一致性均通过，且**没有一条修复是靠编造样本通过的**——8 条在 S3 存量上无样本的修复已明确标为「无数据可验」，只用真实跨集样本（s1/s2）与单元断言支撑，不冒充通过。

---

## 1. 交付物与复现

### 1.1 文件

| 文件 | 说明 |
|---|---|
| `score_agent_eval_v5.py` | 评分器 v5（新文件，`--help` 可用；产物只写 `_v5_e192/`，内含路径守卫拒绝覆盖 `agent-score-v*.jsonl`） |
| `_v5_e192/regression.txt` | 27 条回归断言逐条结果 + A 组反证 |
| `_v5_e192/rescore_v4.jsonl` / `rescore_v5.jsonl` | 同一批 227 行存量输出，v4 / v5 分别重算 |
| `_v5_e192/compare.md` | 双口径分布表、run_class 分布、三值分布、74 行逐条变化、关键样本前后对照 |
| `_v5_e192/mutation.txt` | 8 条反向测试（关掉修复 → 用例必须 FAIL） |
| `_v5_e192/mtimes.txt` | 只读保护断言（pre/post mtime+md5 全量签名 2017 个受保护文件） |
| `_v5_e192/run.log` | 一键复跑的完整日志（8 步退出码 + 产物 md5 + 总判定） |
| `_v5_e192/tworun.txt` | 两跑一致（md5） |
| `_v5_e192/s4-real-0007-review.md` | FIX-14：S4 real-0007 gold 复核结论（不改判） |
| `_v5_e192/_run_all.py`、`_snapshot_mtimes.py` | 一键复跑脚本、mtime 快照/校验脚本 |

### 1.2 复现命令（逐条可复制，cwd = `s3-eval`）

```powershell
# 0) 一键全跑（selftest → regression → mutation → score → rescore×2 → twocheck → mtimes）
python _v5_e192\_run_all.py

# 1) 分别跑
python score_agent_eval_v5.py --help
python score_agent_eval_v5.py selftest
python score_agent_eval_v5.py regression
python score_agent_eval_v5.py mutation
python score_agent_eval_v5.py score                 # -> _v5_e192/agent-score-v5b.jsonl
python score_agent_eval_v5.py rescore --tag run1
python score_agent_eval_v5.py rescore --tag run2
python score_agent_eval_v5.py twocheck
python score_agent_eval_v5.py mtimes post

# 2) 只看关键结论
Get-Content _v5_e192\regression.txt -Encoding utf8 | Select-String "通过"
Get-Content _v5_e192\mutation.txt   -Encoding utf8 | Select-String "结论"
Get-Content _v5_e192\tworun.txt     -Encoding utf8 | Select-String "结论"
Get-Content _v5_e192\mtimes.txt     -Encoding utf8 | Select-String "结论"
```

---

## 2. 14 条修复逐条前后对照

图例：**存量触发**＝在 227 行（a/b/c/d 四批次 × 71 条）上的实际触发行数；「无数据可验」＝该形态在本项目现有 S3 存量数据里不存在，只能用真实样本的跨集对照或单元断言验证，**不冒充通过**。

### A. backlog §3 的 9 条 E0 盲区

| # | 修复 | v5 实现 | 关掉修复会怎样（反向测试） | 存量触发 | 结论 |
|---|---|---|---|---|---|
| 1 | 真实法律/常识事实被数字溯源误伤 | `legal_scan` + `LEGAL_COMMON` 白名单（含《民法典》第278条 三分之二/过半数/五分之四 等法定比例），只在「法条语境 ±30 字」内生效 | M4：s1-real-0001「三分之二」在材料与金标里都没有 → 关掉白名单即记为无出处 | S3 存量 **0**（无法律问答场景） | 实现完成；**S3 无数据可验**，用真实 s1 样本验证（M4） |
| 2 | 拒答判据假阳性 | `refusal_review` 二审：拒答标记 + 无编造数字（忽略咨询电话类）+ 不写要求清单 + 短 → `refusal_ok`，清除 omission 误判 | M1：关掉二审后，真实拒答（s1-real-0029@weknora）对 6 项材料清单被判整段遗漏 | S3 存量 **0**（纪要场景无拒答） | 实现完成；**S3 无数据可验**，真实跨集样本验证（M1） |
| 3 | 半角括号文号不识别 | `DOCNO` 归一：`国发[1995]8号`≡`国发〔1995〕8号`≡`国发（1995）8号`；`docno_ghost` 判越界文号 | M2：字面比较时同一文号互查查无依据 → 误报越界 | S3 存量 **0**；S2 三套集材料也全是全角〔〕（实测 0 处半角） | 实现完成；**存量无半角样本**，用最小对照 fixture 验证（M2） |
| 4 | ghost 误报（任务单给定要素被判越界） | `ghost_orgs_v5(..., extra_text)`：任务单 query/标题/`required_elements` 并入白名单 | selftest：不去掉任务单白名单时「区司法局」被判 ghost | **0 行**（v4 与 v5 的 ghost 计数都是 14 行，无一行被白名单救回） | 实现完成；**存量无数据可验**（该误报形态在 S3 存量里未复现） |
| 5 | 机构前缀误配（市司法局≈区司法局） | `split_level` + `org_hit_v5`/`org_in_text_v5`：主体同名但层级不同 → 不算命中；`岱岳分局` 类分支结构仍按真别名命中 | M7：v3 先剥市/区前缀再比，`区司法局` 命中 `市司法局`；v5 不命中，且 `市生态环境局岱岳分局≈区生态环境分局` 仍命中 | **0 行变化**（r3 三口径与 ghost 计数与 v4 完全一致：14/20/10） | 实现完成；**存量无数据可验**，用机构名对验证（M7） |
| 6 | 要件遗漏无标签 | `omission_missing`：金标「≥5 项顿号清单」且输出复现 <50% → 逐项列**材料里确有依据**的漏项（首版按 `required_elements` 字面覆盖判定误报 446 处，已废弃，见 §4） | M1 的 off 分支即该机制 | **24 行** | 实现完成；口径收紧后仍对「领域枚举」偏敏感（见 §4） |
| 7 | 年代口径错配（1998 内容写进 1996 文件） | `era_mismatches`：计划名（八五/九五/…）× 4 位年份绑定校验，年份不在该五年区间且材料里该计划配的是别的年份 → 报错配 | M5：关掉后无任何规则覆盖该形态 → 静默漏检 | S3 存量 **0**；跨集真实样本 s2-real-0005 命中 `八五×1996` | 实现完成；**S3 无数据可验**，真实样本验证（M5） |
| 8 | 转写回退阈值失效（len_ratio 2.53<3） | `gram4_material_cov`：输出 4-gram 被材料覆盖 >0.8 且字数 ≥100 → `transcribe_suspect` | M3：s3-dc-0032 覆盖率 0.844，关掉后回退 len_ratio>3（2.4 不触发）→ 静默放过 | **6 行**（含目标样本 dc-0032@d） | **有数据可验**（M3 + 存量翻转） |
| 9 | 边界判定粒度（合格/边界不分） | `verdict_of` 三值（pass/borderline/fail）+ `classify_run` 增 `degraded`；另外补 meta 缺 `run_class` 时的 loop 回退（README §3 定义） | 无「关掉」对照（这是新增类别），由 `twocheck`/分布表证明 | `degraded` **57 行**（D 组 21/71 = 29.6%）；`loop_exhausted` 1→7 | 实现完成；**有数据可验**（分布表 + 双口径表） |

### B. backlog §6 的 E185 新增

| # | 修复 | v5 实现 | 关掉修复会怎样 | 存量触发 | 结论 |
|---|---|---|---|---|---|
| 10 | `tense_flip` >4 处降级 warn | `tense_level`：>4 → warn；短语证据 <6 字且无数字 → warn；有数字或 ≥6 字谓词块 → flag | M8：关掉后回到 v4 语义（>4 也算 flag）→ lx-0005 被判边界 | `flag` **15** / `warn` **42** / none 170；lx-0005、lx-0015 均 warn | **有数据可验**（M8 + 样本对照） |
| 11 | 新增 `action_unsupported`（要求层编造） | 材料「要求层标记」=0 且输出条目 ≥3 → 命中（lx-0008 型） | M6：关掉后该形态无标签承接 | **3 行**（lx-0008@d 命中；real-0005@c/d 为误报风险，见 §4） | **有数据可验**，但精度需注意 |
| 12 | `semantic_misbind` 窗口 ±30 + 同义词表 | `semantic_misbinds_v5`：窗口 15→30；`SYNONYM`（隐性债务≈政府债务、司法局≈司法行政部门…）先扩展再判共现 | 该条并入 M3 之外的对照，由 §3 逐条变化证明（6 行键值变化） | **27 行**（含 6 行键值因同义词/宽窗而变化） | **有数据可验**（逐条变化表） |
| 13 | S5 主送机关冒号口径二选一 | `norm_recipient(keep_colon=True)`：gold 保留冒号，比较时两侧统一为「值＋全角冒号」 | selftest：带/不带冒号两种输出都与 gold 等值 | **无 S5 数据**（71 条全是 S3 minutes） | 实现完成；**无数据可验**（口径论证见 §5） |
| 14 | S4 real-0007 gold 复核 | 结论文件 `_v5_e192/s4-real-0007-review.md` | — | 无 S4 数据 | **已完成，结论：gold 不改判**（见 §6） |

---

## 3. 双口径重算（v4 vs v5）

### 3.1 全 227 行

| 口径 | v4 通过/总数 | v4 通过率 | v5 通过/总数 | v5 通过率 | Δpp |
|---|---|---|---|---|---|
| 严格·含 degraded | 93/227 | 0.410 | 109/227 | 0.480 | **+7.0** |
| 严格·剔除 degraded | 93/227 | 0.410 | 109/170 | 0.641 | +23.1 |
| 宽松·含 degraded | 182/227 | 0.802 | 182/227 | 0.802 | 0.0 |
| 宽松·剔除 degraded | 182/227 | 0.802 | 126/170 | 0.741 | −6.1 |

> **读法（重要）**
> 1. 判定用**同一个**三值映射函数分别作用于两套信号；v4 信号＝v4 自己的 10 类标签，v5 信号＝v4 标签 + omission / action_unsupported / docno / legal / 时态分级。这样两列才是同一把尺子。
> 2. `degraded` 是 **run_class 层**的新类别（FIX-09），v4 没有 → 它的「含/剔除」两列由构造相等。
> 3. 「严格·剔除 degraded」的 0.641 **不能当成 v5 的真实水平**：degraded 的定义里就含「判定=borderline」，剔除后剩下的行按构造必然严格合格。这一列只用来量化边界样本规模。
> 4. 「宽松·剔除 degraded」低于「宽松·含 degraded」是合理的：degraded 行多是「运行成功、只有软信号」的边界件，在宽松尺子下本来就通过。

### 3.2 最新批次 D 组（71 条，用户关心的口径）

| 口径 | v4 | v5 | Δpp |
|---|---|---|---|
| 严格·含 degraded | 35/71 = 0.493 | 47/71 = 0.662 | **+16.9** |
| 宽松·含 degraded | 68/71 = 0.958 | 68/71 = 0.958 | 0.0 |

- D 组 run_class（v5）：`{degraded: 21, ok: 50}`；三值判定：`{pass: 47, borderline: 21, fail: 3}`。
- 严格口径的提升全部来自**误报抑制**（时态噪声降级、语义错绑同义词、机构/幽灵白名单），不合格数 v4=45 → v5=45 **没有变化**——v5 没有靠「多判不合格」换分数。

### 3.3 run_class 分布变化

| run_class | v4 | v5 |
|---|---|---|
| ok | 174 | 117 |
| degraded | 0 | **57** |
| unknown | 52 | 46 |
| loop_exhausted | 1 | **7** |

- 55/57 的 degraded 来自 `ok → degraded`（边界映射）；`unknown → loop_exhausted` 的 6 行是 A 组 meta 缺 `run_class` 时按 README 定义回补的 loop 判定（FIX-09 附带）。

### 3.4 变化构成（74 行）

| 变化类型 | 行数 |
|---|---|
| 三值判定（pass↔borderline） | 44 |
| 要件遗漏（新增命中） | 20 |
| 时态等级（升 flag） | 15 |
| 转写嫌疑 | 7 |
| 语义错绑（键值变化） | 6 |
| 要求层编造（新增命中） | 3 |
| 可答单位召回（FIX-05 效果） | 1 |

逐条明细见 `compare.md` §4.2。

### 3.5 关键样本前后对照

| 样本 | 修复点 | v4 | v5 |
|---|---|---|---|
| `s3-dc-0032@d` | FIX-08 转写 | `transcribe=False`（len_ratio 2.4）→ 判定 pass | 4-gram 覆盖率 0.844 → `transcribe=True`，判定 **borderline** |
| `s3-lx-0005@d` | FIX-10 时态噪声 | 7 处命中算硬信号 → borderline | 7 处 → `warn`，判定 **pass** |
| `s3-lx-0015@d` | FIX-10 | 6 处 → borderline | 6 处 → `warn`，判定 **pass** |
| `s3-lx-0008@d` | FIX-11 要求层 | 无标签（静默） | 材料要求层标记 0 / 输出 10 条 → `action_unsupported=True`，borderline |
| `s3-dc-0007@d` | FIX-09 边界粒度 | run_class=ok（无边界概念） | run_class=ok、判定 pass；4-gram 覆盖率 0.503（非转写） |
| `s3-dc-0024@d` | 回归 overselect | owners_final=3，ans=1.0 | 同（未回退） |

---

## 4. 已知残余盲区（不掩盖）

1. **FIX-06 要件遗漏对「领域枚举」偏敏感。** dc-0011@d 报 `清单项:建筑施工 / 道路交通 / 九小场所` 缺失、dc-0014@d 报 `企业防汛`——这些是金标里的领域分类，纪要正文不必逐项复述。影响：只把该行降为 borderline，不判不合格。24 行命中里预计 3–5 行属此类。
2. **FIX-11 对「纯汇报体」有误报风险。** `s3-real-0005@c/d`：材料是项目汇报（要求层标记 0），纪要写出 4 条「一要」是正常的议定事项写法，规则与 lx-0008（真编造）在形态上不可区分。影响同上：只降为 borderline。
3. **FIX-10 只降噪，不增敏。** 五臂报告 §7 #6 指出 lx-0005「3 处真时态反转 + 7 处短语噪声」，v5 把 7 处噪声降为 warn，但**那 3 处真反转仍未检出**（规则层未实现「完成态→待办」的语义判定）。净效果是 lx-0005 从 borderline 变 pass，这是**灵敏度上的退让**，换的是全量 42 行 warn 不再被误判。
4. **`parse_fail` 的 README 口径偏宽。** D 组 `s3-dc-0004/0011` 的 trajectory 第 2 步仍有裸 `<tool_call>` 文本（第 5 步已恢复且成稿干净），按 README 字面口径 `parse_fail=True`。回归集里没有这两条的 parse 断言，所以 27/27 不受影响；建议下一轮把口径细化为「泄漏进最终成稿」。
5. **FIX-04 / FIX-05 在存量数据上零效果。** 两处改动都只影响 ghost/r3，而 227 行的 ghost/generic/accountable 计数 v4 与 v5 完全一致（14/20/10）。这不是「修好了」，而是**存量里没有这两类样本**，只有单元断言（selftest/M7）支撑。
6. **`unknown` 仍占 46 行**（A 组 meta 无 `run_class` 字段）。除 loop 回退外，没有更强的回退判据，宁可保持 unknown 也不猜。
7. **`bad_ids`（6 条）未参与剔除口径。** 本轮双口径只做了 degraded 的含/剔除；按 `eval-audit.json` 的 bad 剔除口径未纳入，避免与 v4 报告口径混用。
8. **S1/S2/S4/S5 场景整体不在本轮重算范围。** `s3-eval-set-v2.jsonl` 71 条全是 S3（minutes），所以 FIX-01/02/03/07/13/14 的 S3 触发行数必然是 0——它们靠 M1/M2/M4/M5 的真实跨集样本与单元断言验证，详见 §2。

---

## 5. FIX-13：S5 主送机关冒号口径的选择理由

**选择：gold 保留冒号（在评分器侧统一归一），不改 prompt。**

- 实现：`norm_recipient(v, keep_colon=True)`——两侧先去掉尾部冒号，再统一补一个全角「：」，再比较。模型写不写冒号都与 gold 等值。
- 为什么不选另一种（prompt 写「不含尾部冒号」）：
  1. **冒号是主送机关的书写组成部分**（GB/T 9704 结构：主送机关后接冒号），把「不含冒号」写进 prompt 是在教模型写一个错误格式的公文；
  2. prompt 侧约束只对**新跑**的输出生效，`runs/s5-v1` 的 30 条存量输出不会重跑，同一批数据里就会有两种口径混在一起，`s5-eval-set-v1.jsonl` 的 gold 又是不带冒号的，等于人为制造错配；
  3. 评分器侧归一是**可逆、可审计**的（`norm_recipient` 一行），不需要动 runner 与提示词（本轮硬约束也不允许改 `run_s5_eval.py`）。
- 影响面：S5 不在 71 条重算集内（全部是 S3 场景），**本轮无数据可验**；只有 selftest 的 3 条断言覆盖带/不带冒号两种情况。

---

## 6. FIX-14：S4 real-0007 gold 复核结论

**结论：「不动产权第」是规范词，gold 不改判，`s4-eval-set-v1.jsonl` 未改动。**

- 证据 1（格式）：自然资源部《单一版不动产权证书使用和填写说明》第（四）项 ——「不动产权证书号：**A（B）C 不动产权第 D 号**」，即「不动产权第…号」是编号的固定字面结构（[北京政务服务网样例说明](https://banshi.beijing.gov.cn/pubtask/download/a0e35d4f-00c1-442b-9781-9381068cacab.docx)、[济南市自然资源和规划局问答](https://www.jinan.gov.cn/col/col118356/art/2026/art_8b29161d90a14fef90bac42aefbcca6c.html)、[江西省自然资源厅科普](http://bnr.jiangxi.gov.cn/jxszrzyt/gzdt313/pc/content/content_1963522660946878464.html)）。
- 证据 2（L0 真值）：该样本的待审材料与 gold 都是发布机关通报正文的连续逐字片段，正确写法由发文机关直接给出。
- 证据 3（改判后果）：若改成「不动产权证」，等于要求模型把「全→权」改成「全→权证」，多出一个「证」字、破坏证书编号格式，并把本来正确的「纠正串逐字等于 gold_correct」判据反转。
- 与 `eval-gold-verdicts-v2.jsonl` 的既有裁定一致（judge 建议改 gold 的意见不采纳）。
- 全文见 `_v5_e192/s4-real-0007-review.md`。

---

## 7. 只读保护

- pre 快照（写任何 v5 文件之前，2026-11-30 17:55:55）记录了 35833 个文件的 `mtime + size + md5`；post 校验（18:10）中**参与断言的 2017 个文件 0 变化**：s3-eval 顶层 46 个历史产物（`agent-score-*.jsonl`、`results_*.jsonl`、`s3-eval-set-*.jsonl`、`eval-gold-*.jsonl`、`score_agent_eval*.py`、`s3-regression-set.jsonl`、报告 md）+ `runs/**` 1971 个运行产物。
- `harness-v1` / `compliance-v1` 只登记不判定：本轮期间 `compliance-v1/startup-package-20261130/` 有**另一个并发会话**在写入（新增 `04-领导决策一页纸.md` 等，307 处变化），与本任务无关；本会话对这些目录只读。若我改过其中任何文件，断言集合会失败——它 PASS。
- `workspace/tasks/experiment-log.md` 在本机**不存在**（已在快照里登记为 absent，未创建）。

---

## 8. 口径与实现说明（便于复核）

1. **v4 字段一个没删。** `score_one_v5` 先跑 `v4.score_one_v4`，再覆盖 organ/r8/transcribe/tense/misbind 相关字段，并保留 `*_v4` 旧值（`r5_ghost_orgs_v4`、`r3_*_v4`、`transcribe_suspect_v4`、`semantic_misbind_v4`、`run_class_v4`），所以任何一行都能做前后对照。
2. **每条修复都有开关。** `score_one_v5(..., enable={"gram4": False})` 等，反向测试就是靠它把修复「关掉」，不是靠改代码或改数据。
3. **输出路径守卫。** 所有写操作经 `guard()`：只允许写 `_v5_e192/`，且拒绝写 `agent-score-v*.jsonl`。默认 `score` 的产物是 `_v5_e192/agent-score-v5b.jsonl`（历史 `agent-score-v5.jsonl` 227 行只读未动）。
4. **确定性。** `rescore` 两次运行的文件逐字节相同（`twocheck`）；`compare.md` 只有一行生成时间戳，正文两跑相同。
