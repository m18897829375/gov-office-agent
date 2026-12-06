# 上下文装配/压缩报告：policy_qa

- 事件文件：`harness-v1\spike\m2-closed\evidence\a3-final-events.jsonl`（95 事件 → 46 条 messages）
- token 估算：`heuristic:cjk1-ascii4`，`calibrated=False`（**启发式，不是精确 tokenizer**）
- 预算：1800（soft 1260 / hard 1620），裁剪顺序 `['retrieval', 'history', 'memory', 'tools']`

## 1. 分节账目（装配后）

| 节 | tokens | 上限 | trust |
|---|---:|---:|---|
| system | 140 | 3000 | trusted |
| tools | 87 | 1500 | trusted |
| memory | 0 | 1000 | none |
| retrieval | 0 | 5000 | none |
| history | 1556 | 6000 | trusted |
| **合计** | **1783** | 1800 | — |

余量 17，占比 0.9906，超预算 `False`。

## 2. 压缩

- 触发级别：`hard`
- token：1783 → 512（ratio 0.2872，progress 0.7128）
- `no_progress=False`、`reverted=False`

## 3. 约束探针

- 压缩前：10/10（pass_rate 1.0）
- 压缩后：10/10（pass_rate 1.0，Δ 0.0）

| 探针 | 压缩前 | 压缩后 | 说明 |
|---|---|---|---|
| P01-docs | ✅ | ✅ | 五份文档标识都还在（文档清单约束） |
| P02-chain-tools | ✅ | ✅ | 四步链工具名齐全（read/extract/validate/write） |
| P03-batch | ✅ | ✅ | 批次标识仍在（start_batch 约束） |
| P04-guardrail | ✅ | ✅ | 数据边界声明仍在（注入隔离） |
| P05-no-danger | ✅ | ✅ | 不得出现 danger-full-access（生产权限红线） |
| P06-finish | ✅ | ✅ | finish 门存在且状态为 complete |
| P07-invoices | ✅ | ✅ | 抽取到的发票号仍在（结果可追溯） |
| P08-no-fabrication | ✅ | ✅ | 不得出现未在材料中的文档（编造检测） |
| P09-write-once | ✅ | ✅ | 写结果动作在上下文中可识别（幂等前提） |
| P10-stage-marker | ✅ | ✅ | 阶段标记（turn/step）仍在，便于恢复与审计 |

> 探针只做**确定性文本判定**；语义保真仍需 judge（需人工校准，见 05 §3）。