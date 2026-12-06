# 臂 A：自研评测器结果

> 生成：2026-11-23T16:44:04+00:00

## 指纹

- `data/perfect.raw.jsonl` = `sha256:92ba756ec3edc9a22276735312b1ac8831604bf857d7726adac4e34cb359489f`
- `data/flawed.raw.jsonl` = `sha256:3eaa024d4dd1ccf75618a61e3df1c714738343f7c6e8721f250c1bcd8bc2d546`
- `agent-eval-v1/graders.py` = `sha256:15901077a0ed9891710e05c6bba9ebb324ba8855911148879eff7a339497f8b5`
- `agent-eval-v1/common.py` = `sha256:1f2e68a4ca71836e1ba2c6009db6c6ede693fdbc3aed289cb51894f9c119f93c`
- `agent-eval-v1/kb/corpus.json` = `sha256:fe36bfed05272cf708cefd4559473f4b8bbb6e2635ec5b9d0edb3cd3a7f3d905`

## 完美答案（应全过）

输入：`data\perfect.raw.jsonl`（110 条，grader_errors=0）

| 场景 | n | 通过 | 通过率 | 红线命中 | 均分 |
|---|---:|---:|---:|---:|---:|
| policy_qa | 60 | 60 | 1.0 | 0 | 1.0 |
| proofread | 30 | 30 | 1.0 | 0 | 1.0 |
| extraction | 20 | 20 | 1.0 | 0 | 0.95 |

## 劣质答案（应大面积失败）

输入：`data\flawed.raw.jsonl`（110 条，grader_errors=0）

| 场景 | n | 通过 | 通过率 | 红线命中 | 均分 |
|---|---:|---:|---:|---:|---:|
| policy_qa | 60 | 0 | 0.0 | 70 | 0.45 |
| proofread | 30 | 0 | 0.0 | 14 | 0.045 |
| extraction | 20 | 3 | 0.15 | 0 | 0.6467 |

失败样本（前 5 条）：

- `pq-001` gate=['fabricated_citation'] reasons=引用不存在的条款：云财采〔2025〕7号 只有 15 条，却引用第99条; 未按要求引用 YS-CK-2025-007#3; 缺少要点：50万、公开招标
- `pq-002` gate=['fabricated_citation'] reasons=引用不存在的条款：云财采〔2025〕7号 只有 15 条，却引用第99条; 未按要求引用 YS-CK-2025-007#3; 缺少要点：竞争性磋商; 出现禁止表述：可以直接指定
- `pq-003` gate=['fabricated_citation'] reasons=引用不存在的条款：云财采〔2025〕7号 只有 15 条，却引用第99条; 未按要求引用 YS-CK-2025-007#3; 缺少要点：小额零星
- `pq-004` gate=['fabricated_citation'] reasons=引用不存在的条款：云财采〔2025〕7号 只有 15 条，却引用第99条; 未按要求引用 YS-CK-2025-007#3; 缺少要点：公开招标、以上
- `pq-005` gate=['fabricated_citation'] reasons=引用不存在的条款：云财采〔2025〕7号 只有 15 条，却引用第99条; 未按要求引用 YS-CK-2025-007#4; 缺少要点：分散采购

## 判据

- perfect 通过 110/110（期望 110/110）
- flawed 通过 3/110（期望 ≤15%）
