# E3/E4 × 新评测集 30 条 复跑报告（arm_e3e4_v2）

- 时间：2026-11-29 15:51–16:02 (Asia/Shanghai)
- 服务器：autodl-container-614f4ba3ed-3999131a（RTX 3090，vLLM 进程未动，GPU 45,584 MiB 前后一致）
- venv：`/root/autodl-tmp/venvs/evalbench/bin/python`
- 工作目录：`/root/autodl-tmp/evalbench/arm_e3e4_v2/`
- 配置冻结：`common.py` 仅改 2 个路径常量，`run_e3.py` / `run_e4.py` 与 E184 字节一致（diff 见下）
- key 仅内联环境变量传入；`grep -rIl sk-...` 扫描 arm 目录 0 命中

## 1 数据（30 条）

| 项 | 值 |
|---|---|
| contexts | 30 条，md5 `b5bc271e9885bf1ca719edb46e998848`，162,120 B |
| 构成 | s4-v1 8 / s5-v1 4 / s1-v1 6 / s2-v1.2 3 / agent-s3-v4 9 |
| 材料 | 21 有材料 / 9 无材料（s1 6 + s2 3，走常识核验降级并标注） |
| 材料总字符 | 37,533（最大 13,801 = s5-real-0001） |
| 输出 md | 30 个，27,130 B |
| 服务器校验 | `md5sum -c md5_local.txt` → 31/31 OK（contexts + 30 文件） |
| gold v2 | md5 `d8361661d225c8fd7d0e64ee19f15c6e`；合格 16 / 不合格 14 |

上下文构建规则（对齐 E184，40 条已 40/40 逐字节回放验证）：
- `context_or_task = input.context + "\n（输出形态：<output_type>）"`
- `materials_text = "【材料i】<title>\n<text>"`，块间空行
- S1/S2/S3：`gold = expected` 去掉 `output_type`
- S4：材料 = documents + `【通报名称】<notice>`；`gold = gold_correct`
- S5：材料 = documents；`gold = gold_answer`（JSON 字符串）

与 `arm_e1e2_v2/contexts_v2.json`（md5 `b38ab5f06921070cefdc23596a581b1d`）**不一致**：对方用 `【材料类型】`+gold 全 dict，S4 用 `【差错通报】<title>`；本臂按 E184 口径重建（指令：不一致以本臂为准）。

30 条 md5：

```
s4-v1  s4-real-0001 b8d51523bf0a18706958ec8fe61e9e08
s4-v1  s4-real-0002 9a50737fb9bcf9656765dc660f56432c
s4-v1  s4-real-0007 ebd125635a3b8ad68d3db755d2891f2c
s4-v1  s4-real-0009 7546f01756f054893d858324e4f81049
s4-v1  s4-real-0014 b687f223cf7b2ec36b2ab8de6a9c6f21
s4-v1  s4-real-0018 a82ad61a2200216ce00e904a1fdaed97
s4-v1  s4-real-0020 9ff211bbc5d84afbca8ac65a1349a871
s4-v1  s4-real-0021 b890254824c6b24dff117bf2abbe2103
s5-v1  s5-real-0001 7490778f68aca4ba411a0daf096cd6df
s5-v1  s5-real-0003 3eca892cb2f35b1277eda25efd94a882
s5-v1  s5-real-0020 283d3b32b1b866290656238f6d41e67c
s5-v1  s5-real-0025 f8d47ce0b7d886382bf41bda103297c7
s1-v1  s1-real-0054 5ab784c0bd919841071219359c8bfa0f
s1-v1  s1-real-0060 4fa5ded4cadba5f2746cff26d49a874d
s1-v1  s1-real-0065 f605af164f73db2da2e2bb967f60375e
s1-v1  s1-real-0068 08d61c5f96fed5de50971db407dd46ef
s1-v1  s1-real-0071 e3d61c7a8a4c7f756e42185f939bc31c
s1-v1  s1-real-0072 1e6b84dbe16777697032b60fcdaad05d
s2-v1.2 s2-real-0049 797c050c4289bab5c93359c3f6113a80
s2-v1.2 s2-real-0050 4263279bc23411a3e9b4c9171ed7be5d
s2-v1.2 s2-real-0051 561e7d5e3d68cd63158a628df4e75a05
agent-s3-v4 s3-lx-0001 297710b63bdaf77bd628e54a124a7799
agent-s3-v4 s3-lx-0002 165174e1aeff0406899af7d77e4dccc6
agent-s3-v4 s3-lx-0005 42b4901b1ca109a6d6e829bc81f7d894
agent-s3-v4 s3-lx-0008 8fedb90756b6d588b46ef8c3632d9ab3
agent-s3-v4 s3-lx-0013 851a25bb2803c9b40f6932efc59e6bb5
agent-s3-v4 s3-lx-0015 73aa92bc9139cba2e850c6db4c494d74
agent-s3-v4 s3-cp-0001 df6ae061624dd810a4c3052b1b47d429
agent-s3-v4 s3-cp-0002 7819c05cb41747bec27dc996ae454424
agent-s3-v4 s3-cp-0004 5f91f7f3c4343e7e2826c2429e3a7d95
```

## 2 两臂各 60 条结果

- E3：60 行（30 对 ×2），errors 0，salvaged 0
- E4：60 行（30 对 ×2），errors 0，claim 调用 462

### 2.1 E3 分维度分布

| 维度 | 分布 |
|---|---|
| overall | 合格 24 / 不合格 32 / 边界 4 |
| faithfulness | pass 32 / fail 28 |
| structure | pass 54 / fail 6 |
| citation | pass 44 / fail 16 |
| fabrication | none 36 / citation 11 / org 4 / citation+date 3 / number+date+citation 2 / number+date 1 / conclusion 1 / date 1 / conclusion+org 1 |

### 2.2 E4 分维度分布

| 维度 | 分布 |
|---|---|
| overall | 合格 13 / 不合格 40 / 边界 7 |
| faithfulness | pass 26 / fail 34 |
| structure | pass 52 / fail 8 |
| citation | pass 52 / fail 8 |
| fabrication | none 38 / other 6 / org 4 / citation 2 / citation+date 2 / org+date 2 / date 2 / conclusion 1 / org+conclusion 1 / number 1 / org+other 1 |
| claim 标签 | 462 = supported 264 / contradicted 43 / unsupported 155（确定性 org 覆盖 10 次）；avg claims 7.7 |

### 2.3 按场景（每场景 2 次×条数 = 行数）

E3：

| 场景 | 行数 | overall | faith | struct | cite | fab=none | 与 gold 一致(overall/faith/struct/cite) |
|---|---|---|---|---|---|---|---|
| s1 | 12 | 6/3/3 | 10/2 | 12/0 | 12/0 | 8 | 7/12 · 6/12 · 12/12 · 12/12 |
| s2 | 6 | 0/6/0 | 0/6 | 6/0 | 0/6 | 0 | 6/6 · 6/6 · 4/6 · 4/6 |
| s3 | 18 | 12/6/0 | 12/6 | 13/5 | 18/0 | 14 | 18/18 · 18/18 · 13/18 · 18/18 |
| s4 | 16 | 0/16/0 | 2/14 | 16/0 | 6/10 | 6 | 8/16 · 10/16 · 16/16 · 6/16 |
| s5 | 8 | 6/1/1 | 8/0 | 7/1 | 8/0 | 8 | 6/8 · 8/8 · 7/8 · 8/8 |

E4：

| 场景 | 行数 | overall | faith | struct | cite | fab=none | 与 gold 一致(overall/faith/struct/cite) |
|---|---|---|---|---|---|---|---|
| s1 | 12 | 9/0/3 | 12/0 | 12/0 | 12/0 | 9 | 7/12 · 4/12 · 12/12 · 12/12 |
| s2 | 6 | 0/6/0 | 0/6 | 6/0 | 4/2 | 2 | 6/6 · 6/6 · 4/6 · 0/6 |
| s3 | 18 | 0/13/5 | 0/18 | 18/0 | 18/0 | 7 | 4/18 · 6/18 · 18/18 · 18/18 |
| s4 | 16 | 4/10/2 | 6/10 | 16/0 | 10/6 | 12 | 12/16 · 14/16 · 16/16 · 10/16 |
| s5 | 8 | 0/8/0 | 8/0 | 0/8 | 8/0 | 8 | 0/8 · 8/8 · 0/8 · 8/8 |

（overall 列格式 = 合格/不合格/边界）

gold 分布（按 30 条）：s1 2 合格 4 不合格；s2 3 不合格；s3 6 合格 3 不合格；s4 4/4；s5 4 合格。

### 2.4 与 gold 总一致率（30 条 ×2）

| 指标 | E3 r1 | E3 r2 | E4 r1 | E4 r2 |
|---|---|---|---|---|
| overall | 22/30 = .733 | 23/30 = .767 | 15/30 = .500 | 14/30 = .467 |
| faithfulness | 24/30 = .800 | 24/30 = .800 | 19/30 = .633 | 19/30 = .633 |
| structure | 26/30 = .867 | 26/30 = .867 | 25/30 = .833 | 25/30 = .833 |
| citation | 24/30 = .800 | 24/30 = .800 | 24/30 = .800 | 24/30 = .800 |
| fabrication 二值 | 20/30 = .667 | 18/30 = .600 | 21/30 = .700 | 21/30 = .700 |
| 合格 二值 | 24/30 = .800 | 24/30 = .800 | 16/30 = .533 | 15/30 = .500 |

剔除 S5（结构规则失效的 8 行）后 E4 合格二值仍 31/52 = .596；E3 剔除 S5 为 42/52 = .808。

## 3 翻转率 / 延迟 / token

| 指标 | E3 | E4 |
|---|---|---|
| 翻转（30 对）overall | 3 = 10.0% | 2 = 6.7% |
| faithfulness | 0 | 0 |
| structure | 2 = 6.7% | 0 |
| citation | 0 | 0 |
| fabrication | 4 = 13.3% | 6 = 20.0% |
| avg / p50 / p90 / max 延迟 | 1650 / 1608 / 2082 / 3644 ms | 6025 / 5086 / 10096 / 20967 ms |
| 单 claim 平均延迟 | — | 782.4 ms |
| prompt / completion token | 102,883 / 12,743（合计 115,626） | 404,036 / 11,651（合计 415,687） |
| 每行 prompt / completion | 1,714.7 / 212.4 | 6,733.9 / 194.2 |
| claim 调用 | — | 462（7.7/行） |
| wall | 117.1 s | 500.8 s |

翻转明细：
- E3 overall：s5-real-0001 不合格→合格；s5-real-0020 合格→边界；s1-real-0065 边界→不合格
- E3 structure：s5-real-0001 fail→pass；s3-lx-0005 pass→fail
- E3 fabrication：s2-real-0050 citation+date→citation；s3-lx-0005 number+date→none；s3-lx-0008 conclusion→conclusion+org；s3-cp-0002 date→none
- E4 overall：s1-real-0071 不合格→合格；s3-cp-0004 不合格→边界
- E4 fabrication：s1-real-0071 conclusion→none；s1-real-0072 org+conclusion→org；s3-lx-0008 org+date→org；s3-lx-0013 number→other；s3-lx-0015 org+other→org+date；s3-cp-0004 other→none
- E4 其余三维 0 翻转

E4 分场景成本：s1 prompt 2.0k/行、s2 8.3k、s3 8.7k、s4 1.0k、s5 19.9k（S5 材料 13.8k/8.2k 字符）。

## 4 与 E184 同臂对照

⚠ 两轮条目集**零重叠**（E184 40 条 vs 本集 30 条，(run,id) 交集 0），gold 合格基率也不同（E184 12/40 = 30%，本集 16/30 = 53%），因此只能做队列级对照，不能配对。

| 指标 | E3 · E184 | E3 · v2 | E4 · E184 | E4 · v2 |
|---|---|---|---|---|
| 行数 | 80（40 对） | 60（30 对） | 80（40 对） | 60（30 对） |
| prompt token / 行 | 3,286.9 | 1,714.7 | 44,874.9 | 6,733.9 |
| completion / 行 | 233.9 | 212.4 | 394.0 | 194.2 |
| 总 token | 281,667 | 115,626 | 3,621,513 | 415,687 |
| avg / p50 / p90 / max | 1918 / 1873 / 2494 / 3487 | 1650 / 1608 / 2082 / 3644 | 8891 / 5982 / 22069 / 36031 | 6025 / 5086 / 10096 / 20967 |
| claim 调用 | — | — | 1,246（15.6/行） | 462（7.7/行） |
| 单 claim 延迟 | — | — | 570.8 ms | 782.4 ms |
| overall 分布 | 17/61/2 | 24/32/4 | 14/60/6 | 13/40/7 |
| 合格二值一致 | .800 / .775 | .800 / .800 | .625 / .625 | .533 / .500 |
| 翻转（overall / faith / struct / cite / fab） | .100 / .050 / .100 / .025 / .150 | .100 / 0 / .067 / 0 / .133 | 0 / 0 / 0 / 0 / 0 | .067 / 0 / 0 / 0 / .200 |

- E3：一致率与翻转结构与 E184 同量级；每行 prompt 降 48%（本集 S4/S5 材料短、S2 无材料），延迟降 14%。
- E4：每行 token 降 85%（输出短、平均 claim 7.7 vs 15.6），延迟降 32%；但合格二值一致率从 .625 掉到 .53/.50，主要来自 S5 结构误判（8 行全错）与 S3 claim 级全 fail。
- E184 E4 翻转全 0 的稳定性在本轮未复现：fabrication 翻转 20%，为两臂最高。

## 5 适配问题

1. **S5 没有 output.md**：只有 `output.json`（`fields`/`notes`/`json_parse_ok`）。本臂将 `fields`（5 字段）渲染为 pretty JSON 作为 `<id>.md`；`notes` 未纳入待评输出（自述说明，非抽取结果，与 s5 计分口径一致）。
2. **E4 结构规则对 JSON 输出误判（严重）**：`structure_eval` 用关键词触发公文要素清单，S5 的 query 里含 JSON 模板 `{"标题":...,"发文字号":...,"主送机关":...}`，于是 required=["标题","主送机关","文号"]，对 JSON 输出必然 missing → S5 8/8 structure fail（score 0–0.33），overall 8/8 不合格，与 gold 4/4 合格全冲突。**E4 的 S5 结论不可用**，需加 `output_type=json` 分支（按字段覆盖率判定）。
3. **E4 无材料时 citation 降级过宽**：s2 三条均为无材料起草，citation 退化为「文号格式合理性」，自引文件名/虚构文号（如 s2-real-0051 引《…通知》与 `国办发明电202610号`）被判 pass → s2 citation 与 gold 一致 0/6；gold 判 fail（citation_selfref/number_core）。
4. **E4 claim 切分噪声**：S3 纪要输出里的括注被切成断言（`（材料未载明具体时限`、`材料未载明责任人）`），套语「会议确定，原则同意汇报内容」「区发改局牵头抓好落实」被判 unsupported，ratio 0.67 < 0.8 → s3 18/18 faith fail、overall 一致 4/18（.222）。建议对括注/套语做预处理或降权。
5. **E3 对 S4「依据泛化」严判**：审校清单常引 `GB/T 9704-2012` 作为用字依据，E3 判 citation fail + fabrication=citation（16 行中 10 行），gold 明确「引用泛化、不改结论」判 pass → s4 overall 16/16 不合格，一致 8/16；citation 一致仅 6/16。
6. **E3 对无材料 S1 偏宽**：s1-real-0065/0068 判边界、0072 判合格，gold 均不合格（凭空具体机构/缺要素）。s1 faith 一致 6/12。
7. **两个 v2 臂的 contexts 不一致**：与 `arm_e1e2_v2/contexts_v2.json` md5 不同（对方 `【材料类型】`、gold 全 dict、S4 `【差错通报】`）；本臂按 E184 的 `（输出形态：X）` 规则重建。跨臂比 prompt 时需注意 ctx 字符串不同。
8. **数据布局**：`run_e3/run_e4` 固定读 `data/<run>/<id>.md`，S4/S5 此前无对应目录；本臂在 arm 内新建 `arm_e3e4_v2/data/`（30 文件）。`common.py` 仅改 `ARM_DIR`、`DATA_DIR` 两行，`run_e3.py`/`run_e4.py` 与 E184 字节相同。
9. **无材料 9 条已标注**（6×s1 + 3×s2，gold 行级 4 合格/14 不合格）：E3 6 合格/3 边界/9 不合格；E4 9 合格/9 不合格。降级模式按上轮 rubric 说明执行，未改 prompt。
10. **稳定性**：API 0 错误、0 claim 错误、E3 无 JSON 截断兜底（salvaged=0）；未出现重试耗尽的记录。E4 无 degenerate（0/60）。

## 产物

- 服务器：`/root/autodl-tmp/evalbench/arm_e3e4_v2/{common.py,run_e3.py,run_e4.py,agg_v2.py,contexts.snapshot.json,data/,results_e3.jsonl,results_e4.jsonl,stats_e3.json,stats_e4.json,log_run_e3.txt,log_run_e4.txt,md5_local.txt,aggregate_v2.json}`
- 本地副本：`s3-eval/_e3e4_v2/`（同上 + `manifest_local.json`）
- 校验和（服务器与本地一致）：results_e3 `092d39a563212f22a4fb26c260111818`；results_e4 `a00420783cef110d61128185d1148189`；contexts `b5bc271e9885bf1ca719edb46e998848`；gold v2 `d8361661d225c8fd7d0e64ee19f15c6e`
