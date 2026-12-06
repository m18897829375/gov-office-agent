# 升级门禁（P1-01 / ② 配套）：pytest + 回归 + parity

> 代码：`tools/regression_gate.py` ｜ 测试：`tests/test_regression_gate.py`
> 设计原则：**只读**既有评测资产，不改断言、不改评分口径、不写评测报告目录。

## 1. 四步门禁

| # | 步骤 | 数据源 | 判定 | 本机实测 |
|---|---|---|---|---|
| 1 | `pytest` 全量 | `tests/` | exit 0 且 `failed=0 error=0 passed>0` | 见 `_wp11_gw/raw/pytest-full.txt` |
| 2 | 永久回归 15 条 | `eval/regressions/cases.json`（只读） | 复用 `eval/gate.py::run_regressions`，15/15 | PASS |
| 3 | S3 回归集 27 条 | `../s3-eval/s3-regression-set.jsonl`（只读） | 结构/引用/断言可解析 | 27 行 / 24 个样本 id / 26 条 Python 可解析 |
| 4 | parity（策略编译期一致性） | `policy/policy.yaml` + `tools.yaml` + `policy.rules.json` | 重编译字节一致 + fingerprint 一致 + 每工具声明 network | PASS（无 opa） |

任一步 FAIL → 整体 FAIL（exit 1），并打印每步耗时与原因。

## 2. 为什么第 3 步不跑 LLM 评分（必须说清楚）

`s3-eval/s3-regression-set.jsonl` 是 27 条**已知失败样本**的回归清单，字段
`assert_metric` 描述“修复后应满足什么”，真正的求值需要：

- 模型侧复跑该样本（需要模型凭据/GPU 服务，本机不在门禁范围内）；
- 用对应版本的评分器（`score_agent_eval_v4.py` 等）产出指标；
- 再对 27 条 `assert_metric` 逐条求值。

本门禁**没有**做上述评分，也不拿历史基线分数冒充“已修复”。它做的是**只读一致性**：

- 27 行、字段齐全、`failure_type` 在已知 5 类内；
- `(id, failure_type)` 不重复，`id` 能在主评测集 `s3-eval-set-v2.jsonl` 找到；
- `assert_metric` 非空；>90% 能被 Python 解析（白名单 AST 节点/函数，不 exec）；
- `trajectory_ref` 本地缺失只记 warning（历史运行目录不保证随仓分发）。

实测发现 1 条人工口径断言 `s3-dc-0024`（`owners_final(output.md 牵头/配合行解析) <= 3 ...`）
不是合法 Python 表达式，门禁登记为 **warning**（26/27 可解析），**没有修改评测集**。

## 3. parity 的口径

本机 `opa` 二进制不存在（`shutil.which("opa") is None`），因此：

- 把 `policy.yaml + tools.yaml` 重新编译到临时文件，与仓库 `policy.rules.json`
  **逐字节比较**；stale 产物 → FAIL；
- `policy_fingerprint` 必须等于 `YamlPolicyEngine.fingerprint`；
- 每个工具的编译元数据必须含 `network`（L1 插件对缺失会 `EGRESS_UNDECLARED`）；
- 结果里显式记录 `opa_available=false`、`mode=compile_time_consistency`，
  **不声称**跑过 OPA parity（OPA 适配器测试在 `tests/test_policy_opa.py`，用 mock server）。

若未来本机/CI 装了 `opa`，门禁只把 `opa_available` 置真并改 mode 名称，仍不会自动起
OPA 服务；真正的 OPA parity 需要单独的 `opa eval`/mock server 用例。

## 4. 运行

```powershell
cd harness-v1
$env:PYTHONPATH="src"

# 完整门禁（约 2 分钟，含全量 pytest）
python tools/regression_gate.py

# 快速门禁（改配置后先跑这个，约 1 秒）
python tools/regression_gate.py --skip-pytest

# 输出 JSON + 落盘
python tools/regression_gate.py --json --out _wp11_gw/raw/gate.json
```

输出示例：

```text
[gate] 1/4 parity                   PASS    0.69s  mode=compile_time_consistency committed_matches=True fp=sha256:2eede8969785
[gate] 2/4 permanent_regressions    PASS    0.47s  15/15 passed
[gate] 3/4 s3_regression_set        PASS    0.01s  27 rows / 24 ids / metric_parseable=26
[gate] 4/4 pytest                   PASS  115.32s  passed=914 failed=0 skipped=0
[gate] PASS total=116.5s
```

## 5. 限制

- 第 3 步是结构门禁，不是“27 条已修复”的证明；
- pytest 全量是**本机串行**执行，未做分片/并行；
- 门禁只覆盖 Python 侧；DSH 插件侧另有 `node --test`（见 `docs/p1-deny-storm.md`）；
- `tools/version_registry.py --check` 是配置漂移门禁，与本门禁串联使用，未塞进 pytest。
