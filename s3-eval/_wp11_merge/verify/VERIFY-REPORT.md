# 合并就绪包校验报告（verify_merge.py）

> 生成 2026-11-30T23:12:06+0800 · 结论 **PASS** · PASS 46 / FAIL 0 / SKIP 1

| 段 | 校验项 | 结果 | 明细 |
|---|---|---|---|
| S1 | frozen 源 14 个 md5 == 基线 | PASS | 全部一致（正式集/语料/历史产物零改动） |
| S1 | reference 漂移 1 个 | SKIP | ['score_s1_eval_v2.py']（脚本类，非本包写入；不计入失败） |
| S2 | s1-eval-set-v1.1.jsonl sha256+行数 | PASS | 100 行 |
| S2 | s1-rag-gold-v2.jsonl sha256+行数 | PASS | 53 行 |
| S2 | proposed_changes.jsonl sha256+行数 | PASS | 9 行 |
| S2 | citation-diff.jsonl sha256+行数 | PASS | 123 行 |
| S2 | content_digest 可复算 | PASS | ac67a47a70c477333e61b025… |
| S2 | gem_version 唯一且为常量 | PASS |  |
| S3 | 行数 100 | PASS | 100 |
| S3 | id 顺序与 base 完全一致 | PASS |  |
| S3 | 每行 = base 字节前缀 + ',' + v2 尾巴 | PASS | 异常 [] |
| S3 | 原有字段键序未变 | PASS | 异常 [] |
| S3 | 原有字段值未变 | PASS | 异常 [] |
| S3 | 追加字段齐全且顺序固定 | PASS | 异常 [] |
| S4 | 3 个 v2 字段与 eval-100-set-v2.jsonl 深度相等 | PASS | 差异 [] |
| S4 | gold_tier_v2 = rebuilt 53 / needs_corpus_add 47 | PASS | {'rebuilt': 53, 'needs_corpus_add': 47} |
| S4 | 引用 123 条 = rebuilt 67 + needs 56 | PASS | 123/67/56 |
| S4 | 页面替代 38 条 / 条款号修正 2 条 | PASS | 38/2 |
| S4 | 可落地 doc_id 的引用 = 68（rebuilt 67 + s1b 索引 1） | PASS | 68 |
| S4 | 所有 rebuilt 引用都有 doc_id | PASS | [] |
| S5 | 行数 53 | PASS | 53 |
| S5 | 每行 = base 字节前缀扩展（原字段逐字保留） | PASS | 前缀异常 [] 值异常 [] |
| S5 | gold_docs_v2 的 doc_id 全部可在语料/补语料落地 | PASS | 缺 [] |
| S5 | 检索金标变化条数 36 / 不变 17 | PASS | 变化 36 条 |
| S5 | gem_version 一致 | PASS |  |
| S6 | 共 9 条 | PASS | 9 |
| S6 | 全部 applied=false | PASS |  |
| S6 | 5 改标 + 2 条款号 + 2 派生 | PASS | {'unanswerable_label': 5, 'article_number': 2, 'duplicate_citation': 2} |
| S6 | 改标对象 = 集内 5 条「不可回答」 | PASS | ['s1-prop-0002', 's1-prop-0010', 's1-real-0006', 's1-real-0013', 's1-real-0014'] |
| S6 | 反证未生效：v1.1 里这 5 条仍是「不可回答」 | PASS |  |
| S6 | 条款号修正对象 = s1-real-0015 / s1-real-0037 | PASS | ['s1-real-0015', 's1-real-0037'] |
| S6 | s1-real-0015 建议处置=hold（risk=high） | PASS | 金标正文并列表述了旧条款号，且 forbidden_claims 明确禁止写错条文号；仅因「新条款 quote 分更高」 |
| S6 | s1-real-0037 建议处置=hold（risk=high） | PASS | 金标正文并列表述了旧条款号，且 forbidden_claims 明确禁止写错条文号；仅因「新条款 quote 分更高」 |
| S7 | 行数 116 = 71 + 45 | PASS | 116 |
| S7 | 前 71 行 == 原语料逐行 | PASS |  |
| S7 | 后 45 行 == 补语料逐行 | PASS |  |
| S7 | corpus-base-71.jsonl 与原语料字节相同 | PASS | 817c28c0c3a5224e582bde68… |
| S7 | corpus-additions-45.jsonl 与补语料字节相同 | PASS |  |
| S7 | SHA256SUMS.txt 逐条可核 | PASS |  |
| S7 | content_digest 可复算 | PASS | deebbc4e430f8ca52fecd7fa… |
| S7 | 116 个 doc_id 无重复 | PASS | 116 |
| S7 | 归一视图 116 篇（供灌库） | PASS |  |
| S9 | 重算 content_digest == 已并入 | PASS | deebbc4e430f8ca52fecd7fa… |
| S9 | 交叉校验 vs _wp10_index 合并视图 | PASS | 逐行（去行尾差异）一致 |
| S8 | 仓内 .py 无任何 loader 引用本包版本目录 | PASS | [] |
| S8 | s1-eval-set-v1.jsonl 字节未变 | PASS |  |
| S8 | _cache/s1kb/corpus.jsonl 字节未变 | PASS |  |

## 段级结论

- S1: **PASS**
- S2: **PASS**
- S3/S4: **PASS**
- S5: **PASS**
- S6: **PASS**
- S7/S9: **PASS**
- S8: **PASS**
