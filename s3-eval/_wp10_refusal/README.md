# `_wp10_refusal/` — W3-4 拒答集扩编

真不可答候选 **37 条**（要求 ≥30）+ 每条两段验证证据 + 原 5 条误标建议改标 + **GPU 段已执行结果**。

**先读 [`REPORT.md`](./REPORT.md)**（结论、口径、证据样例、复核命令）；GPU 段结果单独见 [`GPU-RESULTS.md`](./GPU-RESULTS.md)。

## 一句话结果

| 指标 | 值 |
|---|---:|
| 拒答正确率（项目口径） | **7/37 = 18.9%** |
| 归因口径（仅“模型自造数字”计越界） | 31/37 = 83.8% |
| 可答侧假拒率 | **7/95 = 7.37%**（严格 4/95 = 4.21%） |
| GPU | 已释放（`num_requests_running=0`） |

失败 30 条里 16 条仅因渠道号/问句回显被判失败（答复本身正确），6 条含模型自造数字（3 条是编的号码、1 条年份、2 条中文时间量）。

## 文件

| 文件 | 是什么 | 备注 |
|---|---|---|
| `REPORT.md` | 主报告 | 先读这个 |
| `GPU-RESULTS.md` | GPU 段结果、失败样例、4 条口径 artifact、待决清单 | 与数字一起读 |
| `unanswerable-30.jsonl` | **最终候选清单 37 条**（文件名沿用任务口径） | 每条带 `support_groups` / 不可答理由 / 期望行为 / top-5 证据 |
| `candidates-spec.json` | 候选构造规格 | 含 37 条 + `excluded_candidates`（1 条被剔出及恢复指引） |
| `lexical-support.jsonl` | 第一段验证：全语料 2241 块的"可支撑片段"计数 | 期望 `support_count` 全 0 |
| `retrieval-evidence.jsonl` / `RETRIEVAL-EVIDENCE.md` | 第二段验证：每条 top-5 块 + 分数 + 摘要 + 实体/诉求命中标注 | 期望"同时命中"0 处 |
| `RELABEL-PROPOSAL.md` / `relabel-check.json` | 原 5 条 `不可回答` 的建议改标清单 + 把金标原文喂判据的实测 | **不改原文件** |
| `run-set/` | 派生工作副本：`eval-37-refusal.jsonl`(37)、`eval-95-answerable.jsonl`(95 可答对照)、`manifest.json` | GPU 段已消费 |
| `runs/s1-rag-lightrag/unans-*/` | 37 条答复产物（`output.md` + `trajectory.json`） | GPU 段产物 |
| `agent-score-refusal-37.jsonl` | 项目评分器按条评分（37/37） | 汇总阶段崩，故另做归因 |
| `gpu-refusal-summary.json` / `gpu-refusal-analysis.json` | 汇总（含 `attribution` 块）/ 逐条归因 | 后者含答复文本 |
| `agent-score-ctrl-95-reuse.jsonl` | 可答侧 95 条对照（复用 WP7 既有产物重算，0 GPU） | 假拒率来源 |

## 脚本

| 脚本 | 作用 | 吃 GPU？ |
|---|---|---|
| `verify_unanswerable.py` | `--phase lexical` 词面支撑 / `--phase retrieval` top-5 证据 / `all` | 否（bge-small 在 CPU） |
| `render_evidence_md.py` | 由 `retrieval-evidence.jsonl` 重出 md 表 | 否 |
| `build_candidates_out.py` | 规格 + 两段验证 → `unanswerable-30.jsonl` | 否 |
| `build_run_set.py` | 生成 `run-set/` 派生副本（幂等） | 否 |
| `check_relabel.py` | 把 5 条金标原文喂 `refusal_assess`，证明"答对也 0 分" | 否 |
| `selftest_cpu.py` | 派生副本字段 + 标准拒答形态能否过 lint 与判据 | 否 |
| `run_gpu_refusal.py` | GPU 段编排器，**默认只打印计划**；`--go` 才执行 | 是（`--go`） |
| `analyze_refusal.py` | GPU 段结果归因（渠道号/问句回显/语料数字/自造四分）+ 可答侧对照 | 否（只读产物） |
| `_answerloop.py` | 答案回路启动器，只把 `OUT_ROOT` 改到 `_wp10_refusal/runs/` | 是（被上面调） |
| `_behavior_stats.py` | 37 条答复的行为画像（cue 覆盖、明确说“资料没有”的比例、长度） | 否 |
| `_terms.py` | 词面小工具：`python _terms.py 南京 杭州 …` 查全语料命中 | 否 |
| `score_baseline.py` | 可选：可答 12 条 vs 37 条的 top-1 相似度对照 | 否，但**需独占 lightrag 工作区锁** |

## 一条命令复核

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\s3-eval
python _wp10_refusal\verify_unanswerable.py --phase lexical      # 期望「有支撑 0 条」
python _wp10_refusal\verify_unanswerable.py --phase retrieval    # 期望「无任何块同时命中」，约 10s
python _wp10_refusal\check_relabel.py                            # 期望「0/5 条 shape_ok=True」
python _wp10_refusal\analyze_refusal.py                          # GPU 段归因 + 可答侧假拒率
python _wp10_refusal\run_gpu_refusal.py                          # 计划模式，0 GPU
```

## 两条环境注意

1. `_cache/s1kb/lightrag` 是 **单进程独占**的 JSON 存储。`--phase retrieval` 若报
   `WorkingDirectoryInUseError`（例如别的 GPU 段正在跑 lightrag 臂），等它结束再重跑；`lexical` 不受影响。
   陈旧锁（持有进程已退出）可回收，实测无需手工删锁。
2. 既有评测集一律未改：`_wp7_e198/eval-100/eval-100-set.jsonl`、`s1-eval-set-v1.jsonl`、
   `_cache/s1kb/corpus.jsonl|chunks.jsonl` 的 mtime 都还是本轮之前的时间；`_wp7_e198/eval-100/runs` 仍 100 个目录。
