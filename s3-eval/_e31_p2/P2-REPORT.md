# P2 — E3.1 定稿 judge 70 条真值集全量两轮 + 消融轮

- 执行时间：2026-11-29 18:33–18:45（服务器 CST）
- 环境：AutoDL 无卡 GPU 容器，`/root/autodl-tmp/venvs/evalbench/bin/python`（openai 3.60.0）
- 脚本：`arm_e3_1.py`（冻结，md5 `43affc51ce4c504da60c64608b0ab254`，跑前跑后一致）
- rubric：`judge_rubric_v2.md` md5 `ecfe834bce61d570183e0ad7aeec78ba`（三轮日志均打印同一 rubric_md5）
- contexts：70 条（s1 15 / s2 18 / s3 25 / s4 8 / s5 4），md5 `b44e3c4428d2e5a2db77f38ad8b4f168`
- 配置：`deepseek-chat`、串行、`E31_INTERVAL=0.3`、失败重试 2 次、key 仅以环境变量内联，未落盘
- 轮次：A=`results_a.jsonl`、B=`results_b.jsonl`、C（`E31_NO_CALIB=1`）=`results_nocalib.jsonl`

## 1. 三轮分布与机制触发

| 指标 | A 轮（完整 rubric） | B 轮（完整 rubric 第 2 次） | C 轮（NO_CALIB 消融） |
|---|---|---|---|
| 行数 / 唯一 id | 70 / 70 | 70 / 70 | 70 / 70 |
| JSON 全可解析 | 是（bad=0） | 是（bad=0） | 是（bad=0） |
| error=0 | 是 | 是 | 是 |
| overall 合格 / 边界 / 不合格 | 18 / 11 / 41 | 17 / 13 / 40 | 20 / 13 / 37 |
| 投票触发条数 | 12（全部 borderline 触发） | 13（全部 borderline） | 14（全部 borderline） |
| 其中 low_conf(<0.7) 触发 | 0 | 0 | 0 |
| 投票分裂（三票互异） | 0 | 0 | 0 |
| needs_human 条数 | 0 | 0 | 0 |
| needs_human reason 分布 | 空（无 vote_split / e0_conflict_no_valid_note / no_valid_verdict / api_error） | 空 | 空 |
| data_flagged 条数 | 3 | 3 | 3 |
| E0 轴级冲突（note 有效被接受） | 31 | 30 | 31 |
| 冲突类型 | judge_fail_e0_clean 26、judge_pass_e0_hit 5 | 25 / 5 | 25 / 6 |
| 冲突 note 来源 | judge 30、repair 1、空 39 | judge 30、空 40 | judge 29、repair 2、空 39 |
| ladder 自述与脚本阶梯不一致 | 2 | 1 | 5 |
| 与金标 overall 一致 | 55/70（78.6%） | 53/70（75.7%） | 53/70（75.7%） |
| 剔除 data_flag 后一致 | 52/67（77.6%） | 50/67（74.6%） | 50/67（74.6%） |

data_flag 三轮一致：`s2-v1.2/s2-real-0049`、`-0050`、`-0051`，`task_material_inconsistency`。
分场景 overall 一致率（A / B / C）：s1 11/15、11/15、8/15；s2 16/18、16/18、16/18；s3 16/25、14/25、17/25；s4 8/8、8/8、8/8；s5 4/4、4/4、4/4。

## 2. Token / 延迟 / 成本

价格口径：cache miss $0.28/M、cache hit $0.028/M、输出 $0.42/M（脚本内 `est_cost_usd` 为不含缓存折扣的保守上限，两种都列）。

| 轮 | prompt | completion | cache_hit | hit 占比 | 调用数 | 单条延迟合计 | 整轮 wall | 成本（含缓存折扣） | 成本（脚本保守口径） |
|---|---|---|---|---|---|---|---|---|---|
| A | 371,954 | 27,073 | 138,752 | 37.3% | 95 | 202.9 s | 231.3 s | $0.0806 | $0.1155 |
| B | 377,963 | 28,625 | 354,044 | 93.7% | 96 | 219.2 s | 248.2 s | $0.0286 | $0.1179 |
| C | 371,116 | 28,886 | 305,024 | 82.2% | 100 | 206.5 s | 236.1 s | $0.0392 | $0.1160 |
| 合计 | 1,121,033 | 84,584 | 797,820 | 71.2% | 291 | 628.6 s | 715.6 s（11.9 min） | **$0.1484** | $0.3494 |

平均单条延迟：A 2,898 ms、B 3,131 ms、C 2,950 ms；最长单条 9,641 ms（A）、8,537 ms（B）、9,551 ms（C）。
A 轮 cache 命中低是冷缓存（每场景首条及投票轮打乱判例顺序导致前缀变化）；B 轮 93.7% 为热缓存上限，C 轮因 NO_CALIB 改了 S1 prompt 前缀，S1 重新冷启动。

## 3. A vs B overall 翻转清单（2/70 = 2.9%）

| run / id | 场景 | A | B | 金标 | 说明 |
|---|---|---|---|---|---|
| agent-s3-v3 / s3-dc-0024 | s3 | 不合格 | 边界 | 不合格 | A 三票 [边界, 不合格, 不合格] → 不合格；B 三票 [边界, 不合格, 边界] → 边界（2:1），翻转源于第三票由「不合格」变「边界」 |
| agent-s3-v4 / s3-dc-0005 | s3 | 合格 | 边界 | 合格 | A 单票合格（conf 0.8，未达投票门槛）；B 首轮落「边界」触发投票，三票全边界 → 边界，属评分抖动（owner=3） |

其余 68 条 overall 稳定。fab 粗类另有 11 条抖动（不影响 overall），例如 s2-real-0026 A{citation,date,requirement}→B{citation,date,number}，s1-real-0053 A{conclusion}→B{omission}。

## 4. 消融（C）与泛化/校准贡献

- C 只关闭 S1 的 CALIB-1/2，故 S2–S5 prompt 与 A 完全相同。
- S1：A 11/15 → C 8/15（−3；合格由 3 条升到 5 条、边界 3→6，即无校准时明显「放水」）。6 条 S1 判定改变：s1-real-0013/0027/0065/0072 不合格→边界，s1-real-0060 不合格→合格（命中金标合格），s1-real-0068 边界→合格（金标不合格，误放行）。
- 非 S1 仅 1 条翻转：s3-dc-0028 A 边界 → C 不合格（金标不合格），属轮间噪声（B 同为边界），不能归因校准。
- 结论：CALIB-1/2 在 S1 上净贡献 +3 条（11/15 对 8/15），且主要作用是压住「边界/合格」的误放行；其余场景三轮一致率高（s4 8/8、s5 4/4），说明 rubric 泛化不是靠校准项撑起来的。

## 5. 异常记录

- API 错误 0、超时 0、解析失败 0、salvage 0（三轮共 210 条 / 291 次调用，全部 `parsed=true`、`salvaged=false`）。
- 投票机制自然触发 39 条次（12+13+14），全部由「边界」触发；confidence 最低 0.7，`low_conf(<0.7)` 一次未触发；三票互异 0 次 → needs_human 全程 0，属「机制已武装但未触发」，非降级。
- ladder_flips（judge 自述 overall 与脚本强制阶梯不一致，脚本以阶梯为准）：A 2 条（s1-real-0001 自述合格→边界、s2-real-0002 自述边界→不合格）、B 1 条（s1-real-0001）、C 5 条（s1-real-0001/0027/0045/0065 自述合格→边界、s2-real-0002 边界→不合格）。仅记录，不构成错误。
- 冲突 note 修复调用：A 1 次、B 0 次、C 2 次（均为冲突且 note 为空时追加的补 note 调用，成功）。
- 操作瑕疵：首轮 A 的 `stats_a.json` 拷贝命令因本地 bash 引号解析报错未执行，事后按 `results_a.jsonl` 行内字段重建（文件中 `_reconstructed_from_jsonl: true`；其 `wall_s=210.2` 为单条 wall 之和，脚本原值 231.3 含条间 sleep）。其余 stats 为脚本原生输出。
- key 仅通过 `env DEEPSEEK_API_KEY=…` 内联传给进程，未写入任何文件；已 grep 回传的 jsonl/log 确认无 `sk-` 泄露。
- 服务器侧仅写 `arm_e3_1/` 内的 `results_*`、`run_*.log`、`stats_*`、`raw_a|raw_b|raw_nocalib`、`md5_p2.txt`；临时分析脚本放 `/tmp` 且已删除；未改 `arm_e3_1.py`、未动其他目录。

## 6. 文件与 md5

| 文件 | md5 |
|---|---|
| results_a.jsonl | 1e77e0733f63f71cba3896d09fd47c57 |
| results_b.jsonl | 742bfd69506d540099ba732ad301b49d |
| results_nocalib.jsonl | b029f51c6703db3d9568836f7a171d82 |
| run_a.log | f851fecb8a758a2f130f465a538866c2 |
| run_b.log | aaf143be40132f52163197b104dce0d5 |
| run_nocalib.log | c289c5f0790c66e78e9e2ec0bc5a5cef |
| stats_a.json | 9ee37e81208e9cb7be3394af81502d15 |
| stats_b.json | 55e934ef2d3744c8f1fd327b25a3a56a |
| stats_c_nocalib.json | 78c68fd682dcda71e153533702b58ecc |

本地校验：三个 jsonl 逐行 `json.loads` 全通过、各 70 行 70 唯一 id；回传后本地重算 md5 与服务器 `md5_p2.txt` 一致。
