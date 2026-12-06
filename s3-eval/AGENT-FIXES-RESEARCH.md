# Agent 三类故障的业界处理方式与落地策略

> 日期：2026-11-28　｜　对象：S3 会议纪要 agent（`moe-a3b` + 真工具调用）
> 依据：网络调研（业界框架/开源项目/论文）+ 本项目 52 条真实样本实测
> 实测基线：F1 自检死循环 11.5%、F2 责任主体泛化 21%、F3 编造单位 5 条

---

## 一、业界在这三件事上的共识

### 1.1 循环与终止：**预算 + 签名去重 + 强制交付**，不是调大上限

- 主流框架都有硬预算：LangGraph `recursion_limit` 默认 25、LangChain `max_iterations` 默认 15、OpenAI Agents SDK `max_turns` 默认 10。业界明确把"调高上限来修死循环"列为反模式（[Bounded Loop](https://skillhub.360.com/skills/agentsope/agentsop-bounded-loop)、[V9-Bounded-Execution](https://github.com/jlldavies/go4-llm-design-patterns/blob/d5436508ae612bc257c6b09b214952dfee46d07d/patterns/V9-Bounded-Execution.md)）。
- 光有步数上限不够，要靠**调用签名去重**判断"没进展"：同一工具 + 同一参数重复调用即视为停滞（[LoopGuard](https://pypi.org/project/loopguard-runtime/) 的 repeated / semantic / stall 三类检测器；[toolbreaker](https://pypi.org/project/toolbreaker/0.1.0/) 在同样失败+同样参数时直接 trip）。
- 更上位的模式是**熔断**：在重复错误、成本上升、上下文耗尽、行为成环时中止而非继续（[Circuit Breakers for Agent Loops](https://raw.githubusercontent.com/agentpatterns-ai/website/refs/heads/main/observability/circuit-breakers.md)）。
- 与你们实验日志的结论一致：E32/E33 已经证明"仅靠 prompt + server finish 契约不够，必须外部 controller"，且 **C1+C9 + controller 做到 15/15**。这里要做的就是把 controller 从"判定"升级为"兜底交付"。

### 1.2 责任主体保全：**实体锁 + 抽取式生成 + 逐句接地**

- 业界把"摘要/纪要"的忠实度拆成**原子断言逐条核对**，faithfulness = 被上下文支持的断言比例，生产建议阈值 ≥0.90（[RAGAS faithfulness 口径](https://github.com/ericrisco/rsc-harness/blob/0ecba21e5f91ef622a50507af30384f49473a2a6/skills/rag/references/evaluation.md)）。
- 更强的一档是**抽取式生成 + 独立引用守卫**：生成只用原文片段重组，另一个独立组件复核每条断言的出处，做到 100% grounded（[Extractive generation + citation guard](https://raw.githubusercontent.com/ChelseaKR/sprout/refs/heads/main/docs/adr/0003-extractive-generation-and-citation-guard-for-100pct-groundedness.md)；[anchor-guard](https://pypi.org/project/anchor-guard/0.3.0/) 甚至给出 `doc_id + char_start/char_end` 的字符级引用）。
- 对"主体/人名"这类关键实体，学术界有专门指标 **NEHR（named entity hallucination rate）**，用 NER 精度/召回衡量摘要里实体错配（[HAL 论文](https://helda.helsinki.fi/server/api/core/bitstreams/4b119acf-22ff-4f69-bff7-ecbfd34e5b35/content)）。你们的 S3 prompt 里其实已经有同构设计——`owner` 必须逐字来自 `attendees[].name`，只是这次的真实数据没有 attendees 字段，这条约束就失效了。

### 1.3 编造：**前置门 + 拒答 + 二线检测**

- 工具层前置门：没有取到材料就不允许提交，比事后检测便宜得多。
- 政务/法律场景的通行做法：**要求援引具体条款并附出处；检索不到依据就明确拒答；把幻觉率单独监控而不是只看整体流畅度**（[大模型幻觉在政务和医疗场景如何规避](https://m.zpedu.com/it/ai/47159.html)）。
- 二线可用专用判别模型（HHEM / Patronus Lynx），把"是否被文档支持"当成检索式判别任务；但注意它们也是模型，会引入 judge 同源问题，只能做**抽样监控**，不能当验收口径。

### 1.4 解析失败要单独统计

vLLM 的 hermes parser 是"对整段 `current_text` 重扫 `<tool_call>` 区域"来增量解析的（[hermes_tool_parser](https://docs.vllm.ai/en/latest/api/vllm/tool_parsers/hermes_tool_parser/)），实践中确实会出现解析漏取、tool_call 落进 `content` 的情况（[NousResearch/hermes-agent #48412](https://github.com/NousResearch/hermes-agent/pull/48412) 就是同类问题）。
防法有两层：请求侧用 **structured outputs / guided decoding** 或 `tool_choice="required"` 降低裸文本概率（[vLLM Structured Outputs](https://docs.vllm.ai/en/latest/features/structured_outputs/)）；响应侧必须有恢复逻辑，且**把"解析失败"与"内容失败"分开计数**——我们这次就是先被 323 个"编造单位"误导，实际是 5 条解析漏取。

---

## 二、映射到本项目：措施 → 故障 → 收益

| # | 措施 | 治哪个 | 预期收益（基于实测） | 成本 |
|---|---|---|---|---|
| M1 | **调用签名去重**：`(tool, args_hash)` 第二次出现即回缓存并警告 | F1 | 直接打断 `check_draft↔read_material` 循环 | 低，30 行 |
| M2 | **预算耗尽强制交付**：第 N 步由 runner 强制 `submit_minutes`（用当前最佳草稿） | F1 | 把 6 条"0 字"变成"可人审草稿"，失败从"丢单"降级为"质量风险" | 低 |
| M3 | **预算值按 p99 定**：实测均值 5.5 步、p99 约 8，取 1.5× → 上限 8 保留，但 M1 生效后实际会大幅下降 | F1 | 避免"一刀切调大"反模式 | 极低 |
| M4 | **工具前置门**：未调用 `read_material` 的 `submit_minutes` 直接返回错误 | F3 | 堵住"没材料也写 2000 字" | 低 |
| M5 | **实体锁**：从材料抽组织/人名白名单，生成后校验覆盖率；<1.0 触发一次定向重写 | F2/F3 | 21% 泛化 + 编造单位同时收口 | 中 |
| M6 | **结构化纪要**：输出拆 `{decision, owners[], actions[], not_stated[]}`，`owners` 必须取自白名单枚举 | F2 | 泛化在结构上不可能发生 | 中 |
| M7 | **`not_stated` 显式字段**：材料没写的（地点/时限/分工）必须落到这个字段 | F3 | 把"沉默编造"变成"显式声明缺失" | 低 |
| M8 | **请求侧约束**：`tool_choice` 首步强制 + 结构化输出；响应侧保留已有的 tool_call 恢复 | 解析类 | 裸文本从 5 条降到 ~0 | 低 |
| M9 | **失败分类统计**：`parse_fail / loop_exhausted / content_low_quality / ok` 四类分开报 | 全部 | 避免再把框架问题算成模型问题（本次已吃过一次） | 低 |
| M10 | **evaluator-optimizer 只在不达阈值时启用**：判分 ≥ 阈值即停，最多 2 轮 | F2 | 业界明确建议"能测出增益才加"（[Anthropic 工作流模式](https://claude.com/blog/common-workflow-patterns-for-ai-agents-and-when-to-use-them)） | 中 |
| M11 | 二线 HHEM/Lynx 抽样检测 | F3 | 只能监控，不能当验收口径 | 中 |

---

## 三、建议的实施顺序

### P0（本轮就做，预计把 F1/F3 压到近零）

1. **M1 + M2 + M4 + M9**：都在 runner 侧，不动模型、不动提示词，改完立刻能用同一批 52 条做 A/B。
2. 验收口径：`loop_exhausted` 从 6 降到 0；`parse_fail` 单列；空输出不再计为内容失败。

### P1（下一轮，治 F2）

3. **M5 + M6 + M7**：把纪要从自由文本改成"结论 + 负责人白名单 + 未载明字段"三段式。
4. 验收口径：**责任单位召回从 0.456 提到 ≥0.90**，且主体泛化从 21% 降到 ≤5%。

### P2（可选）

5. **M10**：仅在 M5/M6 仍不达标时启用，并先做"加与不加"的对照，避免无谓的 token 开销。
6. **M11**：只做每周抽检，不进 CI。

---

## 四、两个反面教训（这次实测踩到的）

1. **不要用"提高上限"掩盖死循环。** 我们首轮把 max_steps 设 8，6 条耗尽；如果直接调到 16，只会让每条多烧一倍 token 后仍然没有产出。
2. **不要用总分掩盖失败模式。** 52 条汇总出"结论句 88.5%"看起来还行，但拆开看是"11.5% 根本没交卷 + 21% 交卷但问责链断了"。业界普遍要求把失败模式单列（[Circuit Breakers](https://raw.githubusercontent.com/agentpatterns-ai/website/refs/heads/main/observability/circuit-breakers.md)、RAGAS 分维度），否则优化方向会被平均数带偏。

---

## 五、参考文献

- LoopGuard：https://pypi.org/project/loopguard-runtime/
- toolbreaker：https://pypi.org/project/toolbreaker/0.1.0/
- Bounded Execution 模式：https://github.com/jlldavies/go4-llm-design-patterns/blob/d5436508ae612bc257c6b09b214952dfee46d07d/patterns/V9-Bounded-Execution.md
- Circuit Breakers for Agent Loops：https://raw.githubusercontent.com/agentpatterns-ai/website/refs/heads/main/observability/circuit-breakers.md
- Anthropic 工作流模式：https://claude.com/blog/common-workflow-patterns-for-ai-agents-and-when-to-use-them
- vLLM Structured Outputs：https://docs.vllm.ai/en/latest/features/structured_outputs/
- vLLM hermes tool parser：https://docs.vllm.ai/en/latest/api/vllm/tool_parsers/hermes_tool_parser/
- hermes-agent 解析漏取 issue：https://github.com/NousResearch/hermes-agent/pull/48412
- Extractive generation + citation guard：https://raw.githubusercontent.com/ChelseaKR/sprout/refs/heads/main/docs/adr/0003-extractive-generation-and-citation-guard-for-100pct-groundedness.md
- anchor-guard：https://pypi.org/project/anchor-guard/0.3.0/
- RAGAS faithfulness 口径：https://github.com/ericrisco/rsc-harness/blob/0ecba21e5f91ef622a50507af30384f49473a2a6/skills/rag/references/evaluation.md
- NEHR 指标：https://helda.helsinki.fi/server/api/core/bitstreams/4b119acf-22ff-4f69-bff7-ecbfd34e5b35/content
- 政务幻觉治理实践：https://m.zpedu.com/it/ai/47159.html
