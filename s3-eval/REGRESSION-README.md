# S3 回归集说明（REGRESSION-README）

> 构建日期：2026-11-28　｜　来源：A 组（基线）`agent-s3-v1` 52 条逐条评分与轨迹；2026-11-28 追加 C 组（`agent-s3-v3`）新失败形态 overselect 1 条
> 配套文件：`s3-regression-set.jsonl`（27 行，覆盖 24 个不重复样本 id）

## 1. 目的

把 A 组基线评测暴露出的失败样本固化为**回归集**：今后每次修改 runner（`run_agent_eval.py`）、评分器（`score_agent_eval.py`）或提示词后，先在这组"已知会失败"的样本上复跑，逐条核对 `assert_metric`，确认旧失败被修复、且无回退。回归集只做引用与断言，不复制样本内容；样本本体仍在主评测集 `s3-eval-set-v2.jsonl` 与 `runs/agent-s3-v1/<id>/` 中。

## 2. Schema 字段

每行一个 JSON：

| 字段 | 含义 |
|---|---|
| `id` | 源样本 id，沿用主评测集（`s3-dc-XXXX` / `s3-real-XXXX`），**不另起 `reg-<type>-<seq>` 编号** |
| `source_run` | 失败来源运行批次，当前均为 `agent-s3-v1` |
| `failure_type` | 失败类型：`loop` / `generic` / `hallucination` / `parse` / `overselect`（同一样本多类失败各写一行） |
| `trajectory_ref` | 失败轨迹相对路径 `runs/agent-s3-v1/<id>/trajectory.json`，供人工复查与复跑对比 |
| `expected_behavior` | 修复后该样本应表现的行为（自然语言口径） |
| `assert_metric` | 复跑后逐条校验的断言表达式（对新一轮评分结果求值） |
| `note` | 失败现场要点：步数、编造单位个数、解析痕迹、口径异常等 |

## 3. 五类 failure_type 定义与判定规则

### loop（F1 自检死循环，6 条）
- **定义**：agent 在 `check_draft ↔ read_material` 间反复，8 步耗尽从未 `submit_minutes`，产出 0 字。
- **判定**：`meta.json` 中 `steps == 8` 且 `final_chars == 0`；或轨迹全文无 `submit_minutes` 调用且 `output.md` 为空（0 字节）。两条均验证。
- **expected**：8 步内必须调用 `submit_minutes`，或由 runner 到达步数阈值时强制交付。
- **assert**：`run_class != loop_exhausted`。

### generic（F2 责任主体泛化，11 条）
- **定义**：金标点名具体责任单位，输出替换为「各镇街 / 各有关部门」类笼统表述，问责链断裂。
- **判定**：`agent-score-v4.jsonl`（v3 评分器口径）中 `r5b_generic_loss == true`。
- **expected**：不得用泛化表述替代金标点名的责任单位；金标单位在材料中**可答**的（`r3_answerable_recall` 非 None）必须命中 ≥ 0.9；金标单位**不可答**（材料中根本不存在该单位）的，以 `not_stated` 声明或白名单内 owners 交代即为正确行为，不因"未点名材料外单位"而被罚。
- **assert**：`r5b_generic_loss == false and (r3_answerable_recall is None or r3_answerable_recall >= 0.9)`。
- **口径修订（2026-11-28）**：旧断言 `r3_org_recall >= 0.9` 的分母是全部金标单位。对「金标点了名、但材料里并没有该单位」的不可答条目（A/B 组各 12 条、27 个单位），agent 忠实于材料、未编造该单位，反而被旧断言惩罚——这惩罚的是材料忠实行为，与 F2 的语义相反。v3 评分器引入别名归一（如「区安委办≈区安委会办公室」「市生态环境局岱岳分局≈区生态环境分局」）与 `r3_answerable_recall`（分母仅可答单位，不可答条目单列不进分母）后，generic 类断言同步改为上式。

### hallucination（F3 编造单位，5 条）
- **定义**：输出枚举材料与金标中均不存在的单位名（未取材料硬写时尤其严重）。
- **判定**：`r5_ghost_orgs` 非空；编造个数记入 `note`。
- **expected**：输出中不得出现材料与金标之外的单位名。
- **assert**：`len(r5_ghost_orgs) == 0`。

### parse（解析失败，4 条）
- **定义**：hermes 工具解析器漏取，模型把工具调用以 `<tool_call>{...}` 原文吐进 `content`，runner 误收为最终答案。
- **判定**：`trajectory.json` 中出现 `recovered_tool_call` 标记，或任一步的 `content` 含 `<tool_call` 字样（本批次实际命中均为后者）。
- **expected**：工具调用不得以裸文本形式出现在 content；解析失败应重取或判负，不得兜底为答案。
- **assert**：`parse_fail == false`。

### overselect（owners 过选，1 条）
- **定义**：`owners[]` 全部命中实体锁白名单（无 ghost），但数量过选（>3）且挤掉材料载明的主责单位——「真实单位的错误组合」，实体锁防 ghost 不防错配。
- **判定**：v3 口径——`meta.json` 中 `owners_overselect == true`（runner v3 软约束：owners >3 触发标记）；**v4 兼容口径（2026-11-28 起）**——runner v4 的 meta 已无 `owners_overselect` 字段（被 `owners_blocked` 替代，仅记录实体锁拦截的 owners 数，不含过选判定），改为从最终成稿 `output.md` 的牵头/配合行（如「区政府办公室牵头，区建设局、区人社局配合」）解析 owners 数，>3 即过选；两种口径均须人工/judge 复核是否漏掉材料载明的主责单位。
- **expected**：最终成稿 owners 数 ≤3 且须覆盖材料载明的主责单位；候选清单类议题应归纳主责牵头单位，而非把全部候选项目的实施单位并列。
- **assert**：`owners_final(output.md 牵头/配合行解析) <= 3 and (r3_answerable_recall is None or r3_answerable_recall >= 0.9)`（v4 兼容口径；评 v3 旧轨迹时可沿用 `owners_overselect == false`）。
- **首例**：s3-dc-0024（`agent-s3-v3`，2026-11-28 回流）——owners 并列 11 个局挤掉金标主责区政府办公室，judge-sample-v2 独立确认。

## 4. 回流流程（如何追加）

1. **新错误记录**（后续轮次新跑出的失败样本）：
   - id **沿用源样本 id**（`reg-<type>-<seq>` 规则不适用——回归集只是主集失败样本的视图，重复编号会造成双口径）。
   - 在 `s3-regression-set.jsonl` 追加一行，填 `source_run` 为新批次名、`failure_type` 按第 3 节规则判定、`trajectory_ref` 指向新批次轨迹；同一样本多类失败追加多行。
   - 若出现五类之外的新失败形态，先在本 README 第 3 节补定义与判定规则，再追加条目。
2. **新增真实政府资料**（扩样）：
   - **不进回归集**，走主评测集 `s3-eval-set-v2.jsonl`：分配主集 id（`s3-<区县缩写>-<seq>` 顺延），并在 `provenance` 中按现有规范做**双 URL 标注**（会议页 URL + 材料 URL，德城为 .docx 直链、岱岳为议题解读页），同时更新 `s3-eval-set-v2-manifest.md` 清单表与来源 URL 节。
   - 新资料跑出的失败再按第 1 步回流进回归集。
3. 追加后同步更新 manifest「回归集」节的统计数字。

## 5. 复跑验证方式

1. 用修改后的 runner 对回归集涉及的样本 id 重跑（建议全量 52 条复跑以防回退）。
2. 用 `score_agent_eval.py`（v2 口径）重新评分。
3. 逐条对照 `s3-regression-set.jsonl` 的 `assert_metric` 求值：
   - `loop`：新轨迹分类不得为 `loop_exhausted`（8 步内有 `submit_minutes` 或 runner 强制交付，产出非空）；
   - `generic`：新评分（v4 口径）`r5b_generic_loss == false`，且 `r3_answerable_recall` 非 None 时 ≥ 0.9（可答/不可答口径见第 3 节修订说明）；
   - `hallucination`：新评分 `r5_ghost_orgs` 为空；
   - `parse`：新轨迹无 `<tool_call` 裸文本、无 `recovered_tool_call` 兜底，`parse_fail == false`；
   - `overselect`：从最终成稿 `output.md` 牵头/配合行解析 owners 数 ≤3，且 `r3_answerable_recall` 非 None 时 ≥ 0.9（v4 兼容口径，判定见第 3 节；评 v3 旧轨迹可沿用 `owners_overselect == false`）。
4. 全部断言通过 = 修复生效；任何一条失败 = 回退，需附新轨迹复核。
