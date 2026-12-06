# MERGE-READY：版本化合并就绪包（金标 v2 + 45 篇补语料）

> 状态：**可一键并入 / 可一键回滚 / 可审计 / 默认未激活**
>
> 一句话：金标 v2（rebuilt 53 / needs 47、2 条条款号修正、38 条页面替代）与 45 篇补语料，
> 已经版本化成 `_wp11_merge/` 下可复算的产物；**14 个正式源 md5 全程未变**，
> 没有改任何正式评测集、语料、历史产物、loader 或默认路径。是否并入由你拍板。
>
> 生成 2026-11-30 · 校验结论 **PASS（46 项通过 / 0 失败 / 1 跳过：未并入状态下的语料段）**

---

## 1. 产物清单

### 1.1 可直接消费的版本产物

| 文件 | 行 | 字节 | 说明 |
|---|---:|---:|---|
| `_wp11_merge/versions/s1-eval-set-v1.1.jsonl` | 100 | 599 491 | 评测集 v1.1：base 行**逐字节保留** + 追加 `required_citations_v2` / `gold_tier_v2` / `gold_rebuild_v2` / `gem_version` |
| `_wp11_merge/versions/s1-rag-gold-v2.jsonl` | 53 | 142 413 | 检索金标 v2：base 逐字保留 + `gold_docs_v2` 等 v2 视图 |
| `_wp11_merge/versions/proposed_changes.jsonl` | 9 | 17 936 | 建议变更（5 改标 + 2 条款号 + 2 派生），**全部 `applied=false`** |
| `_wp11_merge/versions/citation-diff.jsonl` | 123 | 75 915 | 引用逐条 old→new + 分类（影响面明细） |
| `_wp11_merge/versions/versions-manifest.json` | — | 3 841 | 计数 / 哈希 / `gem_version` 口径 / 影响面统计 |
| `_wp11_merge/versions/SHA256SUMS.txt` | 4 | 355 | 可独立复核 |

### 1.2 语料 v1.1（新版本目录，不覆盖 `_cache/s1kb`）

| 文件 | 行 | 字节 | 说明 |
|---|---:|---:|---|
| `_wp11_merge/corpus-v1.1/corpus.jsonl` | 116 | 1 314 789 | 71 原行 + 45 补行，**逐字节照抄、不重排** |
| `_wp11_merge/corpus-v1.1/corpus-base-71.jsonl` | 71 | 1 132 842 | 与 `_cache/s1kb/corpus.jsonl` **字节相同**（sha256 一致） |
| `_wp11_merge/corpus-v1.1/corpus-additions-45.jsonl` | 45 | 181 947 | 与 `_wp10_index/corpus-additions.jsonl` 字节相同 |
| `_wp11_merge/corpus-v1.1/corpus.index.jsonl` | 116 | 1 288 336 | 归一视图（补语料 `url`→`source_url`），与既有 `_wp10_index/index/corpus-combined.jsonl` **逐行一致** |
| `_wp11_merge/corpus-v1.1/manifest.json` | — | 2 642 | 源哈希 / 产物哈希 / `content_digest` / 回滚凭据 |
| `_wp11_merge/corpus-v1.1/SHA256SUMS.txt` | 4 | 347 | 可 `certutil -hashfile` 独立复核 |

### 1.3 脚本与证据

| 文件 | 作用 |
|---|---|
| `_wp11_merge/merge_corpus.py` | 语料合并：默认 dry-run；`--apply` / `--check` / `--rollback` / `--relock` |
| `_wp11_merge/build_versions.py` | 生成 `versions/`（幂等：内容不变不重写） |
| `_wp11_merge/plan_index.py` | 索引重建计划 + 切块对齐校验（不建索引、不占 GPU） |
| `_wp11_merge/verify_merge.py` | **一键校验**（S1～S9 共 46 项） |
| `_wp11_merge/mlib.py` | 公共库：路径 / 哈希 / 基线锁 / CRLF 落盘 |
| `_wp11_merge/sources.lock.json` | 18 个源的 md5/sha256 基线（14 frozen + 4 reference） |
| `_wp11_merge/impact.md` | **影响报告**（引用变化面 / 5 条改标 / 2 条条款号 / 索引重建命令与耗时 / 重跑清单） |
| `_wp11_merge/verify/VERIFY-REPORT.md`、`verify.json` | 最近一次校验的逐项报告 |
| `_wp11_merge/verify/01…10-*.txt` | 全流程日志（dry-run → apply → check → 幂等 → rollback → 再 apply → 校验） |
| `_wp11_merge/_work/` | 只读分析底稿（4 个 analyze 脚本 + 构建日志） |

---

## 2. 三分钟上手

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\s3-eval

# 看计划（不落盘）
python _wp11_merge\merge_corpus.py

# 并入（只写 _wp11_merge/corpus-v1.1/，绝不碰 _cache/s1kb）
python _wp11_merge\merge_corpus.py --apply

# 校验（46 项；任一项 FAIL 即 exit 1）
python _wp11_merge\verify_merge.py

# 回滚（删版本目录；删之前先验源文件仍等于基线）
python _wp11_merge\merge_corpus.py --rollback
```

版本产物重建（幂等，内容不变则拒绝重写）：`python _wp11_merge\build_versions.py`

---

## 3. 证据 A：dry-run → apply → 幂等 → rollback → 再 apply

全部日志在 `_wp11_merge/verify/`：

| 步骤 | 日志 | exit | 关键结论 |
|---|---|---:|---|
| ① dry-run | `01-dryrun.txt` | 0 | 116 篇 = 71+45；`content_digest=deebbc4e…`；交叉校验 vs `corpus-combined.jsonl` **PASS**；**未写任何文件** |
| ② apply | `02-apply.txt` | 0 | 写入 `run_id=20261130T230829-12c9ae`；apply 后 14 frozen 源 **全部一致** |
| ③ check | `03-check.txt` | 0 | 4 个产物 sha256 + `content_digest` 全部 OK |
| ④ 再 apply | `04-apply-again-idempotent.txt` | 0 | **幂等命中**：内容一致 → 不重写（`run_id` 未变） |
| ⑤ 索引计划 | `05-plan-index.txt` | 0 | 116 篇 / 2401 块（2241+160），逐篇块数与既有实测一致，160 块正文**逐块相同** |
| ⑥ 并入态校验 | `06-verify-applied.txt` | 0 | **PASS 46 / FAIL 0 / SKIP 1** |
| ⑦ rollback | `07-rollback.txt` | 0 | 回滚前先验源 → 删除 `corpus-v1.1/` → 回滚后源仍**全部一致** |
| ⑧ 回滚后校验 | `08-verify-after-rollback.txt` | 0 | S7 变 SKIP（目录已无），其余仍 PASS → 回滚**干净** |
| ⑨ 再 apply | `09-apply-final.txt` | 0 | 重新生成 `run_id=20261130T230842-760818`，`content_digest` 与 ② **完全相同** → 合并**确定性** |
| ⑩ 最终校验 | `10-verify-final.txt` | 0 | **PASS 46 / FAIL 0 / SKIP 1** |

关键摘录：

```
① [dry-run] 未写入任何文件。
   合并  71 + 45 = 116 篇 （字符 382068 + 46779 = 428847）
   交叉校验 vs _wp10_index\index\corpus-combined.jsonl PASS（逐行一致）
   content_digest = deebbc4e430f8ca52fecd7fa093ca46e61383be472a8a12825d408527fec4075

④ [apply] 幂等命中：corpus-v1.1/ 内容已与本次计划一致（content_digest=deebbc4e430f8ca5…），不重写。

⑦ [rollback] 已删除 corpus-v1.1/（源文件未被触碰）

⑨ [apply] 已写入 …（run_id=20261130T230842-760818）
```

**幂等的定义**：`content_digest` 只覆盖 4 个内容产物（corpus / base-71 / additions-45 / index 视图），
不含 `run_id`、`generated_at` 这类易变字段。②与⑨ 两次独立 apply 的 `content_digest` 完全一致，
说明合并结果与「跑几次、什么时候跑」无关。

---

## 4. 证据 B：原文件 md5 全程未变

基线在**任何写入之前**固化（`sources.lock.json`，生成后不再自动覆盖，`--relock` 才会重写）：

### 4.1 frozen 源（14 个，md5 全程一致）

| 文件 | md5（基线 = 当前） |
|---|---|
| `s1-eval-set-v1.jsonl`（正式评测集 v1） | `803dcd18053851709f02e1e760685125` |
| `s1-rag-gold.jsonl`（检索金标 53） | `f63e6ce22e0adfdf3a7631633adc08a6` |
| `_cache/s1kb/corpus.jsonl`（原语料 71） | `ad1a54481d3eefd0a48101e1549c051d` |
| `_cache/s1kb/chunks.jsonl`（原切块 2241） | `c2ab08d23f6a3ea87691433da809cde1` |
| `_cache/s1kb/corpus_stats.json` | `f5d7283beab6c0beb95dda40b0a1d783` |
| `_wp7_e198/eval-100/eval-100-set.jsonl`（v1.1 的 base） | `e7cc1b949c04546d1a396f50b571e212` |
| `_wp7_e198/eval-100/eval-100-manifest.json` | `0bc92678e1700fcb127de9c6d001c3d0` |
| `_wp7_e198/unanswerable.jsonl`（拒答 5 行） | `3814410f02d20c056e42b25f2bec96ec` |
| `_wp10_gold/eval-100-set-v2.jsonl`（金标 v2 候选） | `7d91f78ed210eb371a5c153f68c8ff72` |
| `_wp10_gold/citation-evidence.jsonl` | `94bcaa058b518a4237d69caa31038f75` |
| `_wp10_index/corpus-additions.jsonl`（补语料 45） | `2569c1efd2293c6b0a30da95b9a7cbe2` |
| `_wp10_index/index/_build_stats.json`（耗时基线） | `180343abb738ba386d8400ec7c00d722` |
| `_wp10_index/index/corpus-combined.jsonl` | `08ff91237d15d37dc4c30a01b1960f7d` |
| `_wp10_index/index/chunks-combined.jsonl` | `90f4215ba43d5aa34193bc79f1a3e72b` |

### 4.2 reference 源（4 个，只做记录）

`run_s1_rag_eval.py`、`score_s1_eval_v2.py`、`_wp10_index/build_index.py`、`_wp10_gold/gold_rebuild_check.py`
属脚本类，允许被并行任务修改；本包不写它们。

**一个必须说明的事实**：`score_s1_eval_v2.py` 在本轮**基线固化之后**被外部任务改写
（23:05:02 基线 `9fc53238…` → 23:06:52 当前 `10f82b00…`，81 092 → 81 084 字节）。
不是本包写入（本包所有写操作都经 `assert_inside()` 限定在 `_wp11_merge/` 内），
本包产物也不依赖它的字节。校验里标为 `reference 漂移 / 不计入失败`，但**没有隐瞒**。

---

## 5. 影响面摘要（详见 `_wp11_merge/impact.md`）

| 维度 | 结论 |
|---|---|
| 引用文本 | 100/100 条会变；123 条引用中**实质变化 53 条**：页面替代 38（其中 27 条新页面就是补语料）、补条款号 13、条款号修正 2；纯写法归一 42；页面待入库 28 |
| 5 条「不可回答」改标 | r_citation 分母 95 → 100；**拒答分母 5 → 0**；WP7「拒答 1/5=20%」这条结论失去分母 |
| 2 条条款号修正 | **建议 hold**：两条的金标正文都并列表述了旧条款号，`forbidden_claims` 明确禁止写错条文号；强行改会出现 2 条重复引用（123 → 121） |
| 语料并入 | 116 篇 / 2 401 块；**needs 47 → 0，rebuilt 53 → 100**（56 条待补引用全落在 45 篇，55 条标题精确相等） |
| 索引重建 | 必须重建；实测 **94.4 s**（CPU，vector-only，`calls_llm=0`），端到端 **105–115 s** |
| 重跑评测 | A 组（数据侧，4 项，可立即跑）：索引重建 / L1 召回 / 新旧对比 / 100 条答案+引用（≈7.2 min）；B 组（需先激活 v2 口径，本轮不做） |
| 覆盖陷阱 | 重跑时**必须**用 `--out-root` / `--out-prefix` 新名字，否则会覆盖 `runs/s1-rag-lightrag`、`agent-score-s1-v2.jsonl`、`_wp10_index/verify/compare.md` 等历史产物 |

---

## 6. 你的复核命令（复制即可跑）

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\s3-eval

# 1) 一键校验：46 项，含「原文件未变」「逐字保留」「未激活」
python _wp11_merge\verify_merge.py
#    期望末行：总结论：PASS（PASS 46 / FAIL 0 / SKIP 1）

# 2) 自己看「原有字段是否真的逐字保留」（不看我的报告，直接比字节）
python -c "import json;b=open('_wp7_e198/eval-100/eval-100-set.jsonl',encoding='utf-8').read().replace(chr(13),'').split(chr(10));n=open('_wp11_merge/versions/s1-eval-set-v1.1.jsonl',encoding='utf-8').read().replace(chr(13),'').split(chr(10));b=[x for x in b if x.strip()];n=[x for x in n if x.strip()];bad=[json.loads(x)['id'] for x,y in zip(b,n) if not (y.startswith(x[:-1]) and y[len(x)-1]==',')];print('非前缀扩展行:',bad,'条数',len(n))"

# 3) 自己核对源文件 md5（对照本报告 §4.1）
python -c "import json,hashlib,pathlib;L=json.load(open('_wp11_merge/sources.lock.json',encoding='utf-8'));rows=[(s['rel'],hashlib.md5(pathlib.Path(s['rel']).read_bytes()).hexdigest()==s['md5']) for s in L['sources'] if s['exists']];print(*[f'{a} {b}' for a,b in rows],sep=chr(10))"

# 4) 语料三态自测（dry-run → apply → check → rollback → 再 apply）
python _wp11_merge\merge_corpus.py
python _wp11_merge\merge_corpus.py --apply
python _wp11_merge\merge_corpus.py --check
python _wp11_merge\merge_corpus.py --rollback
python _wp11_merge\merge_corpus.py --apply

# 5) 索引重建计划（不建索引、不占 GPU）
python _wp11_merge\plan_index.py --strict

# 6) 看建议变更（我一条都没执行）
python -c "import json;[print(p['change_id'],p['kind'],p['id'],p.get('recommendation',''),'applied=%s'%p['applied']) for p in (json.loads(l) for l in open('_wp11_merge/versions/proposed_changes.jsonl',encoding='utf-8'))]"
```

---

## 7. 本轮明确「没做」的事

1. **没有激活**：`s1-eval-set-v1.jsonl`、`s1-rag-gold.jsonl`、`_cache/s1kb/` 一个字节没动；
   仓内 `.py` 无任何默认路径指向 `s1-eval-set-v1.1` / `corpus-v1.1` / `s1-rag-gold-v2`（S8 逐文件扫过）。
2. **没有改 scorer / loader**：所以并入 v1.1 本身**不会改变任何现有分数**——v2 引用在新字段里，
   `score_s1_eval_v2.py` 默认只读旧的 `expected.required_citations`。要评 v2 口径需先按 §5 B 组激活。
3. **没有建索引**：`plan_index.py` 只做计划与切块对齐，索引重建命令与实测耗时写在 `impact.md` §4。
4. **没有执行 9 条建议变更**：`proposed_changes.jsonl` 全部 `applied=false`，且校验里**反证**了
   v1.1 中这 5 条仍是「不可回答」。
5. **没有删/改 `_wp11_merge/` 之外的任何历史产物**；重跑评测的覆盖风险已在 `impact.md` §5 标出。

**需要你拍板的 4 件事**（`impact.md` §6）：5 条改标是否采纳、2 条条款号修正如何裁定、
38 条页面替代是否接受「引页面不引条款」、是否激活。
