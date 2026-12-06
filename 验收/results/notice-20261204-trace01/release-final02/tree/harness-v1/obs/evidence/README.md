# obs 证据索引（T31 = T-20 剩余缺口）

> 生成时间：2026-11-24；全部为本机实跑，未联网、未用 GPU。
> **所有采样证据都由 `obs/sample.py` 的 CLI 生成**（命令见 §3），可逐字复现。

## 1. 成本归因（`obs/cost.py` + `scripts/cost_report.py`）

- `cost-report.json` / `cost-report.md`：对 `harness-v1/experiments/runs/` 的**真实轨迹**聚合
  —— 9 次调用、102 tokens、成本 **0.0**。
  - 成本为 0 不是 bug：`api/models.yaml` 里 `moe-a3b` 的 `cost_per_1k_in/out` 都是 0
    （自建 GPU 没有按 token 的单价）。
  - `token_split=output_only`：`TrajectoryRecord` 只有 tokens 总数，没有 in/out 拆分，
    因此按 output 单价折算并在报告里标注（不假装知道拆分）。
- `cost-report-priced-demo.json` / `.md` + `models-priced-demo.yaml`：**仅演示折算**
  （假设 1.5/3.0 元每千 token）→ 102 tokens ≈ **0.306**。这份文件不代表真实账单。
- `budget-drill.md`：把真实轨迹按租户入账后的预算状态（`obs/budgets.yaml`；
  `default` 租户 2,000,000/日 ⇒ allow）。

## 2. 预算熔断（API）

- `budget-api.md`：TestClient 实跑（`daily_tokens=1000`）：
  - 已用 500/1000 → **200**，无告警头；
  - 已用 900/1000（含调用本身入账）→ **200 + `X-Budget-Warning: 0.917`**；
  - 已用 1000/1000 → **429 `budget_exhausted`**（`details.scope=tenant`）；
  - `GET /v1/usage` 返回快照（tokens 1034、ratio 1.034、status block、reasons）。
- 任务级 `budget.max_tokens` 也已强制（见 `tests/test_api_budget.py::test_task_token_budget_enforced`）：
  该字段此前只存不判，现在有 429 `details.scope=task`。

## 3. 采样与脱敏（`obs/sample.py`）

生成命令（在 `harness-v1/` 目录下执行；`python obs/sample.py --help` 可见全部参数）：

```bash
# 真实 A3 事件 + 审计（跑两次，sha256 一致）
python obs/sample.py --events spike/m2-closed/evidence/a3-final-events.jsonl \
  --audit spike/m2-closed/evidence/a3-final-exec-audit.ndjson \
  --rate 0.2 --seed 20261124 --out obs/evidence/sample-a3

# PII 夹具（全量采样，验证脱敏）
python obs/sample.py --events training/evidence/redaction/pii-events.jsonl \
  --rate 1.0 --seed 7 --out obs/evidence/sample-pii
```

- `sample-a3/`：真实 A3 收口的事件 + 审计（118 条），`rate=0.2, seed=20261124`
  → **19 条（16.1%）**；`determinism.txt` 记录两次运行 sha256
  **`3ba9a490…5dd41e` 完全一致**。
  - 真实数据里没有 PII，`redaction_hits` 为空是正常结果（不是没跑）。
- `sample-pii/`：合成 PII 夹具（4 条，`rate=1.0`）→ 命中
  `id_card / phone / email / abs_path_win` 各 1，产物中均已消失。

## 4. 已知边界

1. `api/openapi.json` **未重新生成**（任务书要求不改既有端点语义、且 08 契约未变）；
   新增的 `GET /v1/usage` 目前只在运行时 OpenAPI 里，建议后续与 08 一并补登记。
2. 成本口径为 output-only（无 in/out 拆分）；真实单价为 0，成本维度在生产不会触发，
   token 维度才是当前可用的熔断手段。
3. 采样对"无标识记录"退化为**内容摘要**作为键（保证确定性、避免整文件同判），
   与按 `task_id+call_id` 采样的口径略有差异，已在 `obs/sample.py` docstring 写明。
