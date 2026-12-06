# 回归 2 条重跑定性：s3-dc-0030 / s3-dc-0032（WP6 · E197 · live rev-C 回归 25/27 的 2 条）

> 结论先行：**6/6 全部复现** → 判 **「可复现」，不是抖动**。
> 复现的只是 `parse_fail` 这条卫生断言；**成稿全部正常（run_class=ok、structured_ok=true、无降级/无 force/无截断、无数据丢失）**。
> 归因：**不能归给 rev-C 的改动**（证据见 §4）；但也不宜再用「抖动」描述 —— 现引擎状态下它会稳定红。
> 因此：**不建议以「全量重跑」来换取 27/27**；25/27 应按真实值记。

---

## 1. 环境与参数（同一 runner / 同一代码 / 同一参数）

| 项 | 值 |
|---|---|
| runner | `run_agent_eval_v5.py`（70428 B，mtime **2026-11-30 19:56:48**，即 rev-C 改码后版本，与 live-revC 全量跑完全同一份文件，本次未改一行） |
| 调用 | `python run_agent_eval_v5.py --engine dsh --ids <id> --overwrite --out-root <run dir>`，其余全走 runner 默认（`--max-steps 10 --timeout 300 --items-file s3-eval-set-v2.jsonl --endpoint http://127.0.0.1:6017/v1/chat/completions`，`temperature=0`、`max_tokens=1600` 均在 runner 内固定） |
| 引擎 | 单进程 **2026-11-30 19:14:33 启动后未重启**（`process_start_time_seconds`=1796037273.45），vLLM **0.31.0**，模型 `moe-a3b` = `Qwen3-30B-A3B-2507-AWQ`，max_model_len 65536 |
| GPU 前置 | `/health`=200，`vllm:num_requests_running`=0、`waiting`=0（开跑前与收工后各验一次，见 `*/run_meta.json.gpu_before/after`） |
| 判定口径 | 直接 import `score_agent_eval_v5.parse_fail_of()`（与回归断言**同一份代码**，未复制未改写） |
| 产物 | `_e197_v5/live-regression-rerun/<id>-r<1..3>/`：runner 原生 `{output.md, structured.json, meta.json, trajectory.json}` + `run_meta.json`（exit/耗时/命令/GPU 快照/裸 XML 步号）+ `stdout.txt`；汇总 `results.json` |

---

## 2. 6 次结果表

| # | run 目录 | exit | `parse_fail` | 裸 `<tool_call>` | 出现步 | 成稿字数 | checks | steps | `run_class` | 墙钟 |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `s3-dc-0030-r1` | 0 | **true** | 有 | step 2（重试后 **step 3 再次**） | 514 | 2 | 7 | `ok` | 9.2 s |
| 2 | `s3-dc-0030-r2` | 0 | **true** | 有 | step 2（重试后 **step 3 再次**） | 298 | 1 | 6 | `ok` | 6.1 s |
| 3 | `s3-dc-0030-r3` | 0 | **true** | 有 | step 2（重试后 **step 3 再次**） | 298 | 1 | 6 | `ok` | 6.0 s |
| 4 | `s3-dc-0032-r1` | 0 | **true** | 有 | step 2（1 次重试即恢复） | 703 | 1 | 4 | `ok` | 8.8 s |
| 5 | `s3-dc-0032-r2` | 0 | **true** | 有 | step 2（1 次重试即恢复） | 703 | 1 | 4 | `ok` | 8.9 s |
| 6 | `s3-dc-0032-r3` | 0 | **true** | 有 | step 2（1 次重试即恢复） | 703 | 1 | 4 | `ok` | 8.8 s |

- **命中 6/6，`parse_fail=true` 6/6**（`results.json.n_parse_fail=6`、`n_bare_tc=6`、`all_clean=false`）。
- 「出现步」为 trajectory 的 step 序号；每轮无效输出会被记两条（`content` 400 字上限 + `"note": "无效输出，重试"` 的 120 字记录），故 0030 显示 `[2,2,3,3]` = **连续两轮无效**；0032 显示 `[2,2]` = 一轮无效。
- 其余字段 6/6 一致：`structured_ok=true`、`warns=[]`、`owners_blocked=0`、`recovered_calls=0`、`truncation_steps=0`、`degraded=false`、`force_delivered=false` —— **交付完整，无数据丢失**。
- `recovered_calls=0` 说明走的是「无效输出，重试」分支（`recover_tool_call()` 未救回），不是 `recovered_tool_call` 兜底分支。
- 两次运行之间成稿仍有轻微抖动（0030 的 r1=514 字 vs r2/r3=298 字；0032 三次 703 字完全相同），但**裸 XML 在 6 次里 0 例外地出现在 step 2**。

### live-revC 原跑与本次对照（同代码同参数）

| 批次 | 0030 | 0032 |
|---|---|---|
| live-revC（71 条全量，20:05–20:06） | steps=4 / 640 字 / **裸 XML** | steps=5 / 797 字 / **裸 XML** |
| 本次 6 次单条重跑 | steps=6–7 / 298–514 字 / **裸 XML 3/3** | steps=4 / 703 字 / **裸 XML 3/3** |
| live-revB（rev-C 改码前，19:45） | steps=4 / 无裸 XML | steps=3 / 无裸 XML |

---

## 3. 判据落地

判据要求：6/6 干净 → 「抖动不可复现」；任一次复现 → 「可复现」。

**实际：6/6 复现（每一条都复现），落到「可复现」分支。**
并且不是「偶发」而是**稳定复现**：同一 item 连跑 3 次，裸 XML 无一例外出现在 step 2。
故原先「模型/引擎格式抖动、重跑可绿」的说法**不成立**——**重跑洗不白这两条**。

---

## 4. 「与 rev-C 改动是否相关」的判断依据

**结论：与该两条的失败不相关（rev-C 代码不可能改变它们的 step 2 输入），但「rev-C 前后行为变了」是事实，需归到模型/引擎侧。**

证据 1 —— rev-C 新增/改动的符号只落在解读体与议程体分支，叙事体不经过：
```
_LEDE_OPEN        : 定义 :173  →  唯一使用点 :700（fill_opening 解读体分支）
_HEADING_PREFIX   : 定义 :587  →  唯一使用点 :597（_interp_first_sentence，解读体专用）
STYLE_AGENDA lint : :872（lint_structured 内，仅 style==议程体）
```
这两条 item 的 `style=叙事体(R1b)`、`kind=领学`，step 2 之前的代码路径（SYSTEM 组装、`read_material`、tool schema）**不执行上述任何一行**；且 `fill_opening` / `lint_structured` 只在 `submit_minutes` / `check_draft` 之后才跑，**晚于** step 2 的模型生成。

证据 2 —— 两条 item 的 step-2 提示输入在 revB 与 revC 完全一致（逐字段比对 meta）：
| 字段 | revB | revC | 本次 |
|---|---|---|---|
| kind / kind_source | 领学 / audit_sidecar | 领学 / audit_sidecar | 领学 / audit_sidecar |
| style / rule | 叙事体 / R1b | 叙事体 / R1b | 叙事体 / R1b |
| length_band | [300,700] | [300,700] | [300,700] |
| material_chars | 1194 / 11869 | 1194 / 11869 | 1194 / 11869 |
| declaration_policy | drop | drop | drop |

证据 3 —— 输入侧文件在两次运行前均未改动：`s3-eval-set-v2.jsonl`（11-29 14:38）、`eval-audit.json`（11-28 11:59）、`style_probe.py`（11-29 20:00）、`score_agent_eval_v3.py`（11-28 14:29）。两次运行只隔 20 分钟，中间唯一的变更就是 `run_agent_eval_v5.py`（19:56:48）的 rev-C A+B。

证据 4 —— **同一引擎进程**（19:14:33 启动，跨 revB 19:45 / revC 20:05 / 本次 21:36 都未重启；vLLM 0.31.0、同一权重、同一采样参数 temperature=0）。在**提示相同**的前提下，revB 时段给出合规 `tool_calls`，revC 时段与本次 6 次给出裸 XML —— 只可能来自**模型侧 tool-call 文本化的数值路径差异**（`temperature=0` 在 vLLM + MoE + 连续批处理下并非逐比特确定：批组成、prefix-cache 命中、MoE all-to-all 归约顺序都会改数值）。本次是「新进程 + 首请求」状态，6/6 稳定落在裸 XML 一侧。

**因此**：不能写成「rev-C 引入」（其改动不在该路径），也不能写成「偶然抖动、重跑即绿」（6/6 反证）。准确表述是：**模型侧格式性缺陷，在 rev-C 批次的引擎/批处理数值状态下被稳定激发，同一上下文下高度可复现。**

补充（供修法参考，未改任何代码）：`recover_tool_call()` 本身对「嵌套 JSON」「缺 `</tool_call>`」都能救回（本次实测两种构造均 RECOVERED），所以 6 次都落到重试分支，说明模型吐出的那段 `{"name":"check_draft","arguments":{"draft":...}}` 的 JSON **本身不可解析/被截断**；`finish_reason=stop` 且 `truncation_steps=0`，即模型自己停了但内容不完整。

---

## 5. 是否建议全量重跑

**不建议以「全量重跑」来把这 2 条跑绿**：本次 6/6 已证明在现引擎状态下重跑不会变绿，全量 71 条重跑只会再消耗 GPU 并重复得到 25/27（同时挤占其他子代理的 GPU）。

可选的三条路（按代价排序，均不在本次授权范围内）：
1. **如实记 25/27**，并把这两条标注为「模型侧 tool-call 文本化，稳定复现，交付完好」；
2. 修 `recover_tool_call()` / 无效输出重试路（例如对 `<tool_call>` 后不可解析的 JSON 做括号配平式截断救援）后，**只重跑这 2 条**验证转绿，不必全量；
3. 若坚持要 27/27，需先改断言口径（把「trajectory 出现 `<tool_call` 字样」从 parse 失败里剔除，改判「是否发生过无效轮」）——**本次未改断言**。

---

## 6. GPU / 资源

- 收工复检：`/health`=**200**，`vllm:num_requests_running`=**0**、`num_requests_waiting`=**0**、`waiting_by_reason{capacity}`=0 → **GPU 已释放**，无残留请求。
- 本次只跑 2 条 × 3 次（合计 6 次单条运行、总墙钟约 48 s），**未跑全量 71 条**。

## 7. 复现方式

```
cd s3-eval
python _e197_v5/live-regression-rerun/do_rerun.py     # 6 次单条运行 + 逐次判定，产出 results.json
```
`do_rerun.py` 只做「调 runner + 收集判定」，不含任何对 runner/断言的修改。
