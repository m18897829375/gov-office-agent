# PAUSE — W3-2 索引扩编（按 lead 要求暂停重活）

时间：2026-11-30 22:08（Asia/Shanghai）
状态：**重活已经全部跑完，现在没有需要恢复的构建**。本文件用于如实交代进度与恢复口径。

## 1. 现在的真实进度（不是中途）

| 步骤 | 状态 | 产物 |
|---|---|---|
| ① 45 篇官方文档正文 | **完成 45/45，失败 0** | `_wp10_index/corpus-additions.jsonl` |
| ② 质量门（≥200 字 / snippet 逐字命中 / 标题+URL 对上） | **完成 45/45 通过** | 同文件内 `parse_status=completed`；`additions-failures.jsonl` 为空 |
| ③ 新索引重建（原 71 篇 + 新增 45 篇） | **完成** 2401 块 / 116 篇 | `_wp10_index/index/lightrag/`、`index/_build_stats.json` |
| ④ 47 条 needs 召回验证（新旧对比） | **完成** | `_wp10_index/verify/recall-{old,new}.jsonl`、`summary-*.json` |
| ⑤ 53 条 rebuilt 防回退 | **完成，0 条回退** | `_wp10_index/verify/compare.json` / `compare.md` |
| ⑥ 报告 `INDEX-EXPAND-REPORT.md` | 只剩写文档（纯文本，不占 CPU） | — |

结论预览：needs 47 条 **文件召回 0/47 → 47/47（@3、@5 同）**，切片召回 0 → 41/47；
rebuilt 53 条 **53/53 文件召回、49/53 切片召回，前后完全不变，0 回退**。

## 2. 抓取情况

- 依赖的官方文档：**45 个 URL / 47 条 needs / 56 条 evidence 行**（去重后 45 篇）。
- **44 篇直接复用** `_wp10_gold/fetched/` 的 html 缓存（上一轮已抓、snippet 已核）；
- **1 篇现场抓取**：`https://www.gov.cn/gongbao/content/2008/content_1107604.htm`
  （《劳动合同法实施条例》全文，459 字主体 + 4691 字正文；限速 ≥0.5 s/站，落 `_wp10_index/fetched-new/`）。
- **缺 0 篇，失败 0 篇**；没有任何空壳文档（质量门不过的不入 `corpus-additions.jsonl`）。

## 3. 现在有没有占 CPU 的进程

- 我启动的进程**全部已退出**（`build_index.py`、两次 `verify_recall.py`、`analyze_details.py` 均已结束）；
- 当前机器上唯一在跑的 python 是 **`_e198plus/a1_ab/judge_e198.py`（pid 42932，非本任务）**，CPU 3.4 s 且不再增长，我没有动它；
- 无后台 job 在跑；**没有需要 kill 的 worker**。

## 4. 恢复时第一条命令

如果只是继续出报告（**不占 CPU、秒级**）：

```bash
cd s3-eval
python _wp10_index/analyze_details.py          # 重算 45/47/53 三张明细表（读缓存，秒级）
python _wp10_index/compare_recall.py           # 重算前后对比（读 recall-*.jsonl，秒级）
```

如果要**从零复跑**（含抓取与嵌入，确认缓存/索引目录已存在时不需要）：

```bash
cd s3-eval
python _wp10_index/build_additions.py          # 45 篇正文（全部命中缓存时 ~3 s，无网络）
python _wp10_index/build_index.py              # 重建索引：2401 块嵌入，约 95 s CPU
python _wp10_index/verify_recall.py --store _wp10_index/index-old/lightrag --tag old
python _wp10_index/verify_recall.py --store _wp10_index/index/lightrag      --tag new
python _wp10_index/compare_recall.py
```

## 5. 复跑资源预估（给 lead 排空闲窗口用）

| 动作 | 耗时 | CPU | 内存 | 网络 |
|---|---|---|---|---|
| `build_additions.py`（45 篇全走缓存） | ~3 s | 单核 | <300 MB | 仅当缓存缺失才抓（本次 1 篇，~1 s） |
| `build_index.py`（2401 块 bge-small 嵌入+落盘） | **95 s**（实测 94.3 s） | 编码阶段吃多核（torch 默认 = 物理核数） | 估计 1.0–1.5 GB（未插桩实测） | 无（HF_HUB_OFFLINE=1） |
| 两次 `verify_recall.py`（各 100 query） | **各约 20–30 s**（含加载模型） | 多核短时 | ~1 GB | 无 |
| `compare` / `analyze` | <2 s ×2 | 单核 | <300 MB | 无 |

**全程不占 GPU**（`device="cpu"`）。真正“重”的只有 `build_index.py` 的 95 秒嵌入，
而且**已经跑完并且产物已落盘**，不需要再排窗口。

## 6. 边界（未变）

- 没有改 `_cache/s1kb/`、`_wp3_e194/`、`_wp10_gold/eval-100-set-v2.jsonl` 任何文件；
- 没有新建评测集；没有动 GPU；
- `corpus-additions.jsonl` 是否并入正式语料，由 lead 决定（本目录自包含，不并入也不影响原链路）。
