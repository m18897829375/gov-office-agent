# context/ — 上下文装配收编（M5-a）

> 范围：**装配 + 分节预算 + 压缩策略抽象 + 约束探针自动评分**。
> 不含长期记忆（记忆属 C 子系统，需先做对比实验 T-12）；不重复实现 DSH 已有的
> `dsh-compaction-basic` / `dsh-compaction-tool-result-pruner` / `dsh-spill-policy`。

## 1. 文件

| 文件 | 作用 |
|---|---|
| `assembler.py` | `Section` / `Budget` / `TokenEstimator` / `assemble()` / `load_budgets()`；分节账目 + 裁剪 + `<untrusted>` 注入隔离 |
| `compactor.py` | `Trigger`（soft 0.7 / hard 0.9）、`ObservationMasking`（零 LLM）、`HeadTailKeep`（头尾逐字 + 墓碑）、`Pipeline`（`minimum_progress` 防抖动 + 硬回退） |
| `probes.py` | 探针 spec 加载与评分（`contains_all` / `contains_any` / `absent` / `regex`） |
| `probes/spec.json` | A3 五文档四步链的 10 条约束探针 |
| `budgets.yaml` | 场景预算（`policy_qa 12000` / `doc_draft 13000` / `minutes 13500` / `proofread 8000` / `extraction 6000`） |
| `report.py` | 离线验证 CLI：事件流 → messages → 装配 → 压缩 → 探针 → `report.json` / `report.md` |
| `evidence/` | 两份真实会话在正常预算与紧张预算下的报告 |

## 2. token 口径（**不是**精确 tokenizer）

`HeuristicEstimator`：CJK 字符 1 字 ≈ 1 token，其余字符 4 字符 ≈ 1 token（向上取整），
`calibrated=False`。报告里每个账目都带 `estimator.calibrated`，**不得**把它当精确 token 数
对外承诺。要精确化需接真实分词器（M6 的 `TokenEstimator` 适配器）。

## 3. 复现

```bash
cd C:\Users\ASUS\Desktop\agent开发项目

# 正常预算（该会话 2.5K token < 12K，不会触发压缩，属预期）
python harness-v1/context/report.py ^
  --events harness-v1\spike\m2-closed\evidence\a3-final-events.jsonl ^
  --scenario policy_qa --out harness-v1\context\evidence\a3-final

# 紧张预算（1800）：触发硬压缩，用来看压缩比与探针保真
python harness-v1/context/report.py ^
  --events harness-v1\spike\m2-closed\evidence\a3-final-events.jsonl ^
  --scenario policy_qa --budget-override 1800 ^
  --out harness-v1\context\evidence\a3-final-tight
```

## 4. 实测（2026-11-24）

| 会话 | 预算 | 装配后 token | 压缩后 token | 压缩比 | 探针通过率（压前→压后） | no_progress |
|---|---:|---:|---:|---:|---|---|
| a3-smoke（H0） | 12000 | 2473 | 2473 | 1.000 | 1.0 → 1.0 | 否（未触发） |
| a3-final（M2 收口） | 12000 | 2519 | 2519 | 1.000 | 1.0 → 1.0 | 否（未触发） |
| a3-final（紧张） | 1800 | 1783 | **512** | **0.287** | 1.0 → 1.0 | 否（progress 0.71） |
| a3-smoke（紧张） | 1800 | 1737 | **466** | **0.268** | **0.9 → 0.9** | 否（progress 0.73） |
| a3-smoke（极紧 + sticky） | **1200** | **1142** | 629 | 0.551 | **1.0 → 1.0** | 否 |
| a3-final（极紧 + sticky） | **1200** | **1188** | 675 | 0.568 | **1.0 → 1.0** | 否 |

> 正常预算下两份真实会话都只有 ~2.5K token，**远低于 12K**，所以"不压缩"才是正确行为；
> 压缩能力用 1800 的紧张预算验证。a3-smoke 在 1800 下的 `P01-docs` miss 暴露了"装配裁剪会丢约束"，
> 已由 **sticky 关键事实段**修复：在裁剪前抽取文档/资源标识、截止期限、角色/审批、禁止动作，
> 独立成节、计入账目、**永不裁剪**（上限 300 token，超出按优先级截断并标 `sticky_truncated`）。
> 1200 预算下两份会话 `P01-docs` 压前压后均为 1.0，sticky 167 token、`sticky_truncated=false`。

## 5. 已知边界

1. 探针是**确定性子串判定**，不是语义保真；语义保真需 judge（未校准，见 05 §3）。
2. 不做 LLM 摘要：中段压缩只有"墓碑"，摘要仍由 DSH 原生 compaction 负责。
3. 记忆（memory）只作为装配输入的一段；写入治理/保留期/遗忘**不在本层**。
4. 裁剪先于压缩：装配按预算裁（`trim_order`），压缩再按比例压；两步都会损失信息，
   所以探针要在**两步之后**再跑一次（本报告即如此）。
5. 首条 `user` 任务陈述受保护，不会被装配裁剪掉（有回归用例）。
