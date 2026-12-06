# _wp10_gold — S1 金标引用重建 v2（工作四·翻身路径，第一阶段）

只做「重建金标引用」，**不跑模型、不占 GPU、不改任何既有文件**（eval-100-set / s1-eval-set-v1 / s1-rag-gold 全部只读）。

## 产物

| 文件 | 说明 |
|---|---|
| `eval-100-set-v2.jsonl` | 100 条候选集，新增 `required_citations_v2` / `gold_tier_v2` / `gold_rebuild_v2`，原字段一字不动 |
| `citation-evidence.jsonl` | 123 条引用逐条证据：命中文件、doc_id、条款号、quote、归一化偏移、40 字上下文 |
| `gold-v2-report.md` | 三档统计 + strict 上限分析 + 补语料清单 + 100 条逐条表 + 待复核点 |
| `spotcheck-sample.md` | 人工抽检包（22 条 ≈ 22%，seed=20261130） |
| `gold_rebuild_check.py` | 一键复查（见下） |
| `build_gold.py` / `goldlib.py` / `fetch_pages.py` / `gen_report.py` | 构建脚本（可复跑） |
| `fetched/` | 45 个官方页的抓取缓存（`.html` 原始 + `.txt` 抽取文本），needs_corpus_add 的 snippet 全在这里逐字核过 |

## 复跑

```bash
cd s3-eval
python _wp10_gold/gold_rebuild_check.py     # 复查：exit 0 当且仅当 rebuilt 档全部命中
python _wp10_gold/build_gold.py             # 重建 v2（读语料+fetched，写 v2/evidence）
python _wp10_gold/gen_report.py             # 重出报告与抽检包
```

`gold_rebuild_check.py` 输出尾部三行固定格式：

```
rebuilt_ok=67/67
needs_corpus=56
unanswerable=0
RESULT: PASS
```

## 口径

- **归一化** = 去掉所有空白（含全角空格 / NBSP）后逐字比对；`offset` 是归一化文本里的字符偏移。
- **条款号**只取正文行首序号（`第X条` / `一、小标题` / `（一）`），不从行内引用猜。
- **quote** 由正文切片生成（整句窗口 ≤130 字），再用归一化子串校验；校验不过整条不写进 v2。
- **三档**：`rebuilt`（引用全部落在 `chunks.jsonl` 库内文件上）/ `needs_corpus_add`（官方正文未入库，给 URL + 已核 snippet）/ `unanswerable_by_corpus`（无官方正文，本批 0 条）。
