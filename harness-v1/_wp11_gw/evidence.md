# P1-01 证据索引（`_wp11_gw/`）

> 采集时间：2026-11-30 23:00–23:30（Asia/Shanghai）｜ 环境：Windows / Python 3.11.8 / `PYTHONPATH=src`
> P1-01 未改 `src/**`、`policy/**`、`scenarios/**`、`mcp/**`、`plugins/**`；
> 唯一既有文件改动是 `tests/test_scenario_pipeline.py` 的边界快照常量（见 §5，归因 P1-02）。

## 1. 目录

```text
_wp11_gw/
  backup/
    README.md                       # 改动声明 + 并发工作流归因
    manifest.json                   # 15 个采集时点文件的 sha256
    baseline/                       # 只读快照（采集时点）
    tests/test_scenario_pipeline.py.bak   # 唯一改动的既有文件：改前原文
  external-changes.json             # P1-01 期间其他工作流改动的文件 + hash（归因）
  existing-file-diff.patch          # 既有文件改动 old→new（仅快照常量）
  changes.diff                      # 全部新增文件 vs /dev/null
  scripts/
    run_all.ps1                     # 一键复跑（版本→崩溃→护栏→门禁→pytest→FastMCP）
    backup_baseline.ps1             # 重新采集备份
    make_diff.py                    # 生成 changes.diff
    probe_fastmcp_underscore.py     # FastMCP 1.27.0 下划线参数取证
  raw/                              # 原始输出（见下表）
  evidence.md                       # 本文件
```

## 2. 原始输出（最终）

| 文件 | 命令 | 结果 |
|---|---|---|
| `raw/pytest-baseline-before.txt` | `PYTHONPATH=src python -m pytest -q`（23:02，动手前） | **810 passed / 0 failed / 0 skipped**，100.45s |
| `raw/pytest-new-tests.txt` | `pytest tests/test_gov_doc_stub.py tests/test_version_registry.py tests/test_regression_gate.py -q` | **23 passed**，2.69s |
| `raw/pytest-full.txt` | `PYTHONPATH=src python -m pytest -q -p no:cacheprovider`（23:34 最终） | **914 passed / 0 failed / 0 skipped**，108.16s |
| `raw/gate.json` | `python tools/regression_gate.py --json --out raw/gate.json` | **PASS**：pytest 914 / 永久回归 15/15 / S3 27 行 / parity PASS，116.5s |
| `raw/gate-full.stdout.txt` | 同上（人读 stdout） | 四步 PASS |
| `raw/gate-quick.json` | `python tools/regression_gate.py --skip-pytest --json` | PASS（1.1s，改配置后用） |
| `raw/versions-check.txt` | `python tools/version_registry.py --check` | PASS：11 个组件无漂移 |
| `raw/crash-drill-summary.json` | `python tools/crash_recovery_drill.py --json` | PASS：exit=9、unknown=1、effects 1→1、duplicates=0、pending 1→0、audit_chain_ok=true |
| `raw/deny-storm.json` | `python tools/deny_storm_drill.py --json` | PASS：max_denies=3、cancel_count=1、audit_decisions=5、plugin_tests=9/9 |
| `raw/fastmcp-underscore.txt` | `python _wp11_gw/scripts/probe_fastmcp_underscore.py` | `InvalidSignature: Parameter _simulate ... cannot start with '_'`（mcp 1.27.0） |
| `raw/postgres-env.txt` | 见 `docs/p1-postgres-switch.md` §1 | PG17/18 在跑、5432 开、无口令、无 compose/迁移 |

### 2.1 关于 914 vs 810

914 = 810（P1-01 动手前基线）+ 23（P1-01 新增）
+ 81（**并发工作流 P1-02/P1-03 在 23:05 之后新增/修改的测试**，如身份注入、OPS 等）。
这不是 P1-01 的数字游戏：P1-01 的验收锚点是 810→833；914 是收口时整棵树的实况，
且 **0 failed / 0 skipped**。并发文件清单与 hash 见 `external-changes.json`。

## 3. 崩溃演练产物（`raw/crash-drill/`）

- `pre-resume-state.json`：崩溃后、恢复前的 journal/envelope/tool_calls 快照；
- `recovery-ledger.jsonl`：1 条 `TOOL_OUTCOME_UNKNOWN`（envelope=claimed、tool_call=pending）；
- `drill-summary.json`：完整断言与数字；
- `gov_docs.json`：崩溃前已落盘的公文（恢复后仍为 1 条，create 日志 1 条）；
- `runtime/{state.db,journal.ndjson,audit.jsonl,trajectory.jsonl}`：SQLite + NDJSON 证据。

## 4. 版本登记

`tools/versions.json`：11 个组件（policy×3、prompt×5、profile×2、tool adapter×1），
首次 `revision=1`，每个组件都有 `changelog`。`--check` 显示无漂移。

## 5. 既有文件改动（唯一一处）

`tests/test_scenario_pipeline.py`：

```diff
-    assert summary["boundary"]["src"]["digest"].startswith("sha256:7358865b")
+    # 归因 P1-02：gateway.py 增加身份注入审计字段，src 边界快照变化
+    assert summary["boundary"]["src"]["digest"].startswith("sha256:b0972850")
```

- 改前备份：`backup/tests/test_scenario_pipeline.py.bak`
- old→new：`7358865b…` → `b0972850…`（14 个 src 文件的内容摘要）
- 行为断言未动；后续任何再改 `src/gateway.py` 的 PR 必须重新 re-derive 该常量并在
  PR 说明里写 old→new。

## 6. 并发工作流说明

P1 期间同一工作树有多个 builder。`external-changes.json` 记录：`gateway.py`、
`api/app.py`、`api/auth.py` 以及 4 个新增测试文件分别在 23:05–23:12 被其他工作流
创建/修改。它们不是 P1-01 的改动，也不属于 P1-01 的验收范围；P1-01 的验收以
`pytest-baseline-before.txt`（810）+ 新增 23 条 + 最终整树 914/0/0 为准。

