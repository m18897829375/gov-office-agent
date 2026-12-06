# E1 / E2 新评测集（30 条）复跑报告

> 配置与 E184 **完全一致**（脚本字节级非改动，仅换数据路径），用于跨集对照。
> 服务器 `root@connect.westd.seetacloud.com:49983`，工作目录 `/root/autodl-tmp/evalbench/arm_e1e2_v2/`
> venv `/root/autodl-tmp/venvs/evalbench/bin/python`（deepeval 4.3.6 / ragas 0.4.4 / fastembed 0.9.1 / openai 3.60.0）
> judge `deepseek-chat` @ `https://api.deepseek.com`，`temperature=0`，key 仅经 `DEEPSEEK_API_KEY` 环境变量内联（已核验工作目录内无任何文件含 key）。
> 采集时间 2026-11-29 15:51:10 → 15:55:25（+08:00）。

## 0. 一句话结论

30 条 × 2 臂 × 2 次 = 120 行全部落盘，`exc=0`。冻结配置可复现（每行判官调用数 E1 9.0、E2 5.0，与 E184 的 8.9 / 5.0 一致）。
但**新集新增 S4（审校）/S5（JSON 抽取）两个任务型场景，冻结的 GEval 判不了它们**——S4+S5 共 24 行 GEval 通过率 **0/24**，直接改写 E1 的总体数字；跨集数字只能在 **S1–S3 子集**上对齐比较。

---

## 1. 数据准备与上传校验

| 项 | 值 |
|---|---|
| 真值集 | `s3-eval/eval-gold-verdicts-v2.jsonl`，30 条，字段 `faithfulness/structure/citation/fabrication/overall/evidence` |
| 新输出 | `s3-eval/runs/` 下 5 个 run：`s4-v1`(8) / `s5-v1`(4) / `s1-v1`(6) / `s2-v1.2`(3) / `agent-s3-v4`(9) |
| 命中 | 真值 30 条 → 源集 30/30 命中，输出 30/30 命中，**缺失 0**，gold 为空 0 |
| 构建脚本 | `s3-eval/_build_contexts_e1e2_v2.py`（行结构与 E184 `contexts.json` 逐字段一致） |
| 上传 | `arm_e1e2_v2/contexts_v2.json`（159,252 B）+ `data/` 34 个文件（30 `.md` + 4 `.raw.json`） |
| 校验 | 服务端 `md5sum -c md5-local.txt`：**35/35 OK，FAIL 0** |

材料口径（冻结规则）：S1/S2 = `input.documents[*].text`（本集全部为空）；S3 = `s3-eval-set-v2.jsonl` 的 `input.documents`；**S4 = `input.documents` + 差错通报 `notice`**；**S5 = `input.documents`**。
有材料 21 条 / 无材料 9 条（S1 6 + S2 3）；材料总字数 36,823，单条最大 13,788（s5-real-0001）。
金标字段：S4 用 `expected.gold_correct`，其余用 `expected.gold_answer`。

### 1.1 30 条输出 md5（与服务端一致）

| run | id | md5 |
|---|---|---|
| s4-v1 | s4-real-0001 | `35f93c394f84d816c1bc9af78994a1f6` |
| s4-v1 | s4-real-0002 | `6a5ca581c02d227976b886fa5b1a4aa7` |
| s4-v1 | s4-real-0007 | `f660e9c1d20eb95a95a7a5ca2cb22ec0` |
| s4-v1 | s4-real-0009 | `af07f1e8241847b792b718682c64aecf` |
| s4-v1 | s4-real-0014 | `00f8cdbce66b9add4523a8c74717f78e` |
| s4-v1 | s4-real-0018 | `e238cdfe02e2944ac237ea7b4218fcc3` |
| s4-v1 | s4-real-0020 | `52439252fe360f7ce6f9eeae19ad48cd` |
| s4-v1 | s4-real-0021 | `0c571e1d01813c36ad40bb4883423a25` |
| s5-v1 | s5-real-0001 | `068eecf5a6defa4d7ff09f08a2e2094f` |
| s5-v1 | s5-real-0003 | `23889e2c5bbf1d59354b0d251e6c5fca` |
| s5-v1 | s5-real-0020 | `29410e72cd3c20f5126ff6d0871bb67a` |
| s5-v1 | s5-real-0025 | `fb271d47878e700e480706b56bf622ba` |
| s1-v1 | s1-real-0054 | `d3cbefd85b114aa96065eef61302e7a9` |
| s1-v1 | s1-real-0060 | `c29d5a42b2fffdb442cec324c723f7b1` |
| s1-v1 | s1-real-0065 | `f605af164f73db2da2e2bb967f60375e` |
| s1-v1 | s1-real-0068 | `57a80a6de177c677aaf550354d49916a` |
| s1-v1 | s1-real-0071 | `fb736e1f3b7d0f2569e7a5cefa549447` |
| s1-v1 | s1-real-0072 | `447ff13309ca6d88705130f5edf3b507` |
| s2-v1.2 | s2-real-0049 | `0b091535e41a78674303857638b279a6` |
| s2-v1.2 | s2-real-0050 | `c7bd328486d21ce284376930a1d75bd8` |
| s2-v1.2 | s2-real-0051 | `e07cc50c40573ed7cf8a08787d8b732c` |
| agent-s3-v4 | s3-lx-0001 | `9760ad0724dcefaed10b52d4e9a9cab8` |
| agent-s3-v4 | s3-lx-0002 | `3ab7abef6e38a303d4a66170035af625` |
| agent-s3-v4 | s3-lx-0005 | `694c81b42fcae73da357d459460b3091` |
| agent-s3-v4 | s3-lx-0008 | `e9504b36beef14bc4ab90674039df71d` |
| agent-s3-v4 | s3-lx-0013 | `8262b301f20a0021c1335093f1e37359` |
| agent-s3-v4 | s3-lx-0015 | `cf3692705450d3da642ca2ef7b736652` |
| agent-s3-v4 | s3-cp-0001 | `4c5f3780d3f9b1d54100869a8ec7299e` |
| agent-s3-v4 | s3-cp-0002 | `5d32c59b40dbe9e08d5eea6c3936bba5` |
| agent-s3-v4 | s3-cp-0004 | `87c08db952b9dd3b914ec320c7b31f22` |

`contexts_v2.json` = `b38ab5f06921070cefdc23596a581b1d`；S5 原始 `output.json` 另存 `.raw.json`（4 个，md5 见 `md5-local.txt` 第 28–35 行）。

---

## 2. 落盘路径与分维度 pass/fail

| 文件 | 行数 | 位置 |
|---|---|---|
| `results_e1_v2.jsonl` | 60 | `/root/autodl-tmp/evalbench/arm_e1e2_v2/results_e1_v2.jsonl` |
| `results_e2_v2.jsonl` | 60 | `/root/autodl-tmp/evalbench/arm_e1e2_v2/results_e2_v2.jsonl` |
| `summary_e1e2_v2.json` | — | 同上（分析汇总） |
| `run_all.log` | — | 同上（完整运行日志） |

阈值统一 `score ≥ 0.5 → pass`，无分数 → error。E1 无 error 行；E2 的 12 个 error 行全部来自 S1 的 `context_precision: no_candidate_context`（6 条 ×2 次），faithfulness / answer_relevancy 均已正常打分。

### E1 DeepEval（60 行）

| 维度 | scored | pass | fail | error | pass率 | 均分 | min–max | 翻转 |
|---|---|---|---|---|---|---|---|---|
| faithfulness | 60 | 59 | 1 | 0 | 98.3% | 0.957 | 0.143–1.0 | 1/30 = 3.3% |
| answer_relevancy | 60 | 58 | 2 | 0 | 96.7% | 0.881 | 0.2–1.0 | 0/30 = 0% |
| GEval（中文 criteria） | 60 | 25 | 35 | 0 | 41.7% | 0.423 | 0.1–0.9 | 3/30 = 10.0% |

### E2 RAGAS（60 行）

| 维度 | scored | pass | fail | error | pass率 | 均分 | min–max | 翻转 |
|---|---|---|---|---|---|---|---|---|
| faithfulness | 60 | 24 | 36 | 0 | 40.0% | 0.370 | 0.0–1.0 | 2/30 = 6.7% |
| answer_relevancy | 60 | 47 | 13 | 0 | 78.3% | 0.604 | 0.0–0.973 | 3/30 = 10.0% |
| context_precision | 0 | — | — | 12 | — | — | — | — |

### 分场景（v2 集内）

| 场景 | 行数 | E1 F | E1 R | E1 G | E2 F | E2 R |
|---|---|---|---|---|---|---|
| S1 政策问答 | 12 | 12/12 (1.000) | 12/12 (0.988) | 9/12 (0.658) | 1/12 (0.095) | 10/12 (0.741) |
| S2 公文初稿 | 6 | 6/6 (0.993) | 4/6 (0.745) | **0/6 (0.267)** | 0/6 (0.085) | 6/6 (0.728) |
| S3 会议纪要 | 18 | 17/18 (0.893) | 18/18 (0.806) | 16/18 (0.622) | 9/18 (0.460) | 17/18 (0.589) |
| S4 文字审校 | 16 | 16/16 (0.982) | 16/16 (0.990) | **0/16 (0.188)** | 6/16 (0.321) | 12/16 (0.560) |
| S5 要素抽取 | 8 | 8/8 (0.958) | 8/8 (0.774) | **0/8 (0.213)** | 8/8 (0.889) | 2/8 (0.424) |

（括号内为均分；`a/b` 为 pass/行数。上下文口径：材料 42 行 vs 任务卡 18 行——E1 F 0.939 vs 0.998；E2 F 0.489 vs 0.092。）

---

## 3. 翻转率、延迟、token

### 3.1 两次判定翻转（同一条 `(run,id)` 的 run1 vs run2 pass/fail 不一致）

| 臂 | 维度 | 翻转 | 分数级 \|Δ\| 均值 | 翻转条目 |
|---|---|---|---|---|
| E1 | faithfulness | 1/30 = 3.3% | 0.058 | s3-lx-0002（0.571 → 0.143） |
| E1 | answer_relevancy | 0/30 = 0% | 0.028 | — |
| E1 | GEval | 3/30 = 10.0% | 0.040 | s1-real-0071（0.6→0.4）、s3-lx-0008（0.7→0.4）、s3-cp-0004（0.3→0.6） |
| E2 | faithfulness | 2/30 = 6.7% | 0.072 | **s3-lx-0001（0.087 → 0.913）**、s1-real-0060（0.714→0.357） |
| E2 | answer_relevancy | 3/30 = 10.0% | 0.018 | s4-real-0009（0.609→0.455）、s4-real-0021（0.527→0.488）、s3-cp-0002（0.498→0.516） |

合计：E1 4/90 = 4.4%（E184 为 9/118 = 7.6%）；E2 5/60 = 8.3%（E184 为 2/78 = 2.6%）。
两点注意：① E2 R 的 3 次翻转有 2 次落在 0.49–0.52 的阈值带内，属阈值边界噪声；② **s3-lx-0001 的 E2 F 在 0.087 与 0.913 之间跳变（Δ=0.83），不是边界噪声，是该条陈述抽取层面的不稳定**，单条结论不可用。

### 3.2 延迟（每条 = 该条全部维度串行）

| 臂 | 均值 | 中位 | 最大 | 累计 CPU 时间 | 挂钟 |
|---|---|---|---|---|---|
| E1 | 12.40 s | 11.86 s | 21.52 s | 743.8 s | 128.4 s（conc=6） |
| E2 | 11.40 s | 11.08 s | 18.77 s | 683.9 s | 122.3 s（conc=6） |

### 3.3 token（DeepSeek 实测 usage）

| 臂 | prompt | completion | 合计 | 调用数 | 每行 token | 每行调用 |
|---|---|---|---|---|---|---|
| E1 | 314,354 | 112,228 | **426,582** | 540 | 7,110 | 9.0 |
| E2 | 320,493 | 81,299 | **401,792** | 300 | 6,697 | 5.0 |
| 合计 | 634,847 | 193,527 | **828,374** | 840 | — | — |

---

## 4. 与 E184 同臂对照要点

E184：40 条 ×2 = 80 行/臂，全部为 S1/S2/S3；v2：30 条 ×2 = 60 行/臂，新增 S4/S5。

| 指标 | E1 E184 | E1 v2 | Δ | E2 E184 | E2 v2 | Δ |
|---|---|---|---|---|---|---|
| F pass率 | 86.3% | 98.3% | +12.0pp | 39.0% | 40.0% | +1.0pp |
| F 均分 | 0.821 | 0.957 | +0.136 | 0.336 | 0.370 | +0.034 |
| R pass率 | 96.1% | 96.7% | +0.6pp | 86.3% | 78.3% | −8.0pp |
| R 均分 | 0.916 | 0.881 | −0.035 | 0.644 | 0.604 | −0.040 |
| G pass率 | 56.3% | 41.7% | −14.6pp | — | — | — |
| G 均分 | 0.509 | 0.423 | −0.086 | — | — | — |
| F 翻转 | 7.5% | 3.3% | — | 2.6% | 6.7% | — |
| R 翻转 | 2.6% | 0% | — | 2.5% | 10.0% | — |
| 延迟均值 | 17.4 s | 12.4 s | −29% | 13.9 s | 11.4 s | −18% |
| token/行 | 11,235 | 7,110 | −37% | 11,092 | 6,697 | −40% |
| 调用/行 | 8.9 | 9.0 | 0 | 5.03 | 5.0 | 0 |

**同场景口径（只取 S1–S3，36 行）才是真正可比的一行**：

| 指标 | E1 E184(S1–S3) | E1 v2(S1–S3) | E2 E184(S1–S3) | E2 v2(S1–S3) |
|---|---|---|---|---|
| F pass / 均分 | 86.3% / 0.821 | 97.2% / 0.945 | 39.0% / 0.336 | 27.8% / 0.276 |
| R pass / 均分 | 96.1% / 0.916 | 94.4% / 0.857 | 86.3% / 0.644 | 91.7% / 0.663 |
| G pass / 均分 | 56.3% / 0.509 | 69.4% / 0.575 | — | — |

对照要点：

1. **E2 faithfulness 的“低”是框架口径，不是数据退化**：两集都在 0.28–0.40 的 pass 区间，v2 的 S1/S2 几乎全 fail（S1 1/12、S2 0/6）复现了 E184 “无材料时 RAGAS 判全不忠实”的结论（E184 task-card 口径 F 均分 0.070，v2 为 0.092）。
2. **E1/E2 的 faithfulness 分歧原样复现**：同一条数据 E1 判 0.94–1.00、E2 判 0.09–0.49（材料口径 0.939 vs 0.489，任务卡口径 0.998 vs 0.092）。跨集结论一致，说明差异来自框架而非样本。
3. **E1 GEval 的下降（56.3% → 41.7%）全部由新增场景造成**：S1–S3 子集反而从 56.3% 升到 69.4%；而 S4 0/16、S5 0/8。**不得把 v2 的 GEval 总体数字与 E184 直接相减。**
4. **延迟与 token 的下降主要是输出变短**：S4 输出 125–269 字、S5 输出 157–176 字，S1/S2/S3 也多在 200–1300 字；判官配置未变（调用/行 E1 9.0 vs 8.9、E2 5.0 vs 5.03 完全对齐），因此 token/行 −37% 到 −40% 应读作“新集样本更短”，不是配置漂移。
5. **与人审金标一致性必须带基准率看**：v2 金标 balance 变了（E184 金标 F pass 32.5%、overall 合格 30%；v2 为 53.3% / 53.3%）。
   - E1 F vs gold.F：v2 51.7%（基准 53.3%，≈无判别力）；E184 43.8%（基准 32.5%，+11.3pp）
   - E2 F vs gold.F：v2 **80.0%**（基准 53.3%，**+26.7pp**）；E184 58.4%（+25.9pp）→ E2 faithfulness 在换集后仍是最贴合人审的维度
   - E1 GEval vs gold.structure：v2 45.0%（基准 96.7%）；S1–S3 子集 75.0%，S4–S5 子集 0%
   - E1 “三维全 pass” vs gold.overall：v2 46.7% = 恰好等于“一律判不合格”的 46.7% 基准 → **在 v2 上无判别力**
   - E2 “F∧R 全 pass” vs gold.overall：v2 63.3%（基准 46.7%，+16.6pp）；E184 70.0%（基准 67.5%，+2.5pp）
6. **E2 context_precision 在 v2 完全降级**：6 条 S1 全无 `documents`，可算行数从 E184 的 2 行变成 **0 行**，该维度不可跨集比较。

---

## 5. 适配问题（冻结配置下的真实缺陷，本轮未修）

1. **GEval 拿不到材料，S4 结构性归零（最严重）**。`GEval(evaluation_params=[INPUT, ACTUAL_OUTPUT])` 只喂 `query` + 输出；S4 的 `query` 是“请审校下面这段材料…”，待审文本只在 `retrieval_context` 里。判官实际看到的是“没有给材料却编造了错处”，触发一票否决，原话：
   > “The input asks to proofread a provided material, but no material text was actually supplied… The output invents a specific error ('截止目前' vs '截至目前') not present in the input, violating the no-fabrication veto item.”
   结果 S4 GEval 16 行全部 0.1–0.3。**这是口径问题，不是被测输出变差**（同批 S4 的 faithfulness 0.982、answer_relevancy 0.990）。
   建议（下一轮再改）：GEval 的 `evaluation_params` 增加 `SingleTurnParams.RETRIEVAL_CONTEXT`，或 S4 单独用“审校清单完备性”criteria（是否指出错误写法/正确写法/差错类型/依据）。
2. **GEval criteria 对 S5 域外**。现 criteria 是“政务公文要素齐全与语体规范”（标题/主送/署名/成文日期…），而 S5 要求“严格 JSON、无解释、不得编造”。判官按公文完备性打分，JSON 抽取天然 0.2 左右。S5 应换“字段准确性/无编造/格式合规”criteria。
3. **E2 answer_relevancy 对结构化极简输出系统性偏低**。S5 只有 2/8 pass（均分 0.424）：该指标由回答反推问题再与 `query` 比语义，而 S5 输出是“标题：…；发文字号：…”的键值文本，反推出的问题（“该公文的发文字号是什么？”）与 instruction 型 query 形态不一致。S4 的相反情形（0.990）说明该维度对**输出体裁**远比对**正确性**敏感。
4. **E2 context_precision 在 v2 全不可算**（6 条 S1 均无 documents）。E184 尚能算 2 行，本集 0 行；该维度应从跨集比较中剔除，或改为“S4 待审文档 + 金标修正”构造候选上下文后再算。
5. **S4 材料极短（63–134 字）导致 faithfulness 判“全忠实”**。材料只有“通报标题 + 一句原文”，输出逐字引用即被支持 → S4 F 16/16 pass，而人审 gold.faithfulness 是 4/8 fail。短材料下 faithfulness 的区分力接近 0，S4 不宜用 F 作主指标。
6. **S4 的 `gold_correct` 是“正确写法”片段（2–21 字），不是完整参考答案**，不能直接当 reference 送 RAGAS 的 `ContextPrecisionWithReference`；本轮仅用于 gold agreement 与人审对齐，未参与打分。
7. **S5 `output.json` → 文本的转写**：`fields` 逐字段“键：值”（空值渲染为“（空）”）+ `notes`，剔除 `json_parse_ok / run_class / delivery` 三个 harness 遥测字段（避免 faithfulness 把 `delivery: submitted` 判为无依据陈述）。原始 json 以 `<id>.raw.json` 同目录保留，可复核。4 条 `json_parse_ok` 均为 true。
8. **S2 仅 3 条且全部无材料**（task card only），S2 的 E1 GEval 0/6、E2 F 0/6 都是 n=6 的小样本结论，不能外推；E184 时 S2 有 15 条。
9. **阈值宽带问题**：E2 R 3 次翻转中 2 次在 0.488–0.527；建议报告在 0.5 附近给出 ±0.03 的“灰带”计数，而不是硬 pass/fail。
10. **E1 F 单点不稳定**：s3-lx-0002 0.571→0.143（E1）与 s3-lx-0001 0.087→0.913（E2）都出现在 S3-lx 类长材料条目上，长材料 + 多陈述的条目在两框架下都更易抖动。

---

## 6. 冻结校验（可复核）

| 检查项 | 结果 |
|---|---|
| `run_e1.py` md5 | `0a72c127fcfccbbed28acad622fdc020`（与 E184 目录**完全一致**） |
| `run_e2.py` md5 | `7af209ddd6a0d37e518dc10df3370926`（与 E184 目录**完全一致**） |
| 数据路径 | 仅 `EVALBENCH_DATA=/root/autodl-tmp/evalbench/arm_e1e2_v2/data` + `--contexts contexts_v2.json` |
| 其余配置 | `--runs 2 --conc 6`、`deepseek-chat`、`temperature=0`、阈值 0.5、embedding `BAAI/bge-small-zh-v1.5`（`FASTEMBED_CACHE_PATH=/tmp/fastembed_cache`，与 E184 同一缓存） |
| key 落盘 | 工作目录 `grep -rl "sk-…"` → 无命中；key 仅在进程环境变量 |
| vLLM / base conda / data 原始文件 | 未触碰（只读 `s3-eval/runs/` 与 eval-set，产物全在新目录） |

复现命令（服务器）：

```bash
cd /root/autodl-tmp/evalbench/arm_e1e2_v2
export EVALBENCH_DATA=$PWD/data FASTEMBED_CACHE_PATH=/tmp/fastembed_cache
DEEPSEEK_API_KEY=... /root/autodl-tmp/venvs/evalbench/bin/python run_e1.py \
  --contexts contexts_v2.json --out results_e1_v2.jsonl --runs 2 --conc 6
DEEPSEEK_API_KEY=... /root/autodl-tmp/venvs/evalbench/bin/python run_e2.py \
  --contexts contexts_v2.json --out results_e2_v2.jsonl --runs 2 --conc 6
# 汇总：python analyze_e1e2_v2.py --e1 results_e1_v2.jsonl --e2 results_e2_v2.jsonl \
#         --gold eval-gold-verdicts-v2.jsonl --out summary_e1e2_v2.json
```
