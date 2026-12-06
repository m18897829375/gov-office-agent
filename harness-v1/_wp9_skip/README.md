# 15 条 skip 清零：三级路径回退（不新建同级目录）

- 位置：`harness-v1/_wp9_skip/`（builder: skip-fix）
- 时间：2026-11-30 21:46–21:58（Asia/Shanghai）
- 约束遵守：**未创建** `agent开发项目\agent-eval-v1`；**未改** `deploy/bundle/tree/**`（只读）；
  未删任何 skip 标记 / 用例 / 未加 xfail；未动阈值与断言口径；未提权。

## 一、结论（一句话）

把 `agent-eval-v1` 的定位从「同级项目目录硬编码」改成**三级路径回退**
（`AGENT_EVAL_ROOT` → 同级 → 仓内 `deploy/bundle/tree`），15 条 skip 全部转为 **passed**，
回退链全落空时**仍然 fail-closed**（测试 skip / gate 退出码 2），且**不创建任何目录**。

| 验收项 | 实测结果 | 日志 |
|---|---|---|
| 全量 `PYTHONPATH=src python -m pytest -q` | **810 passed / 0 skipped / 0 failed**（21:49 101.57s；21:56 复跑 85.02s，同结果） | `logs/pytest-full-after.txt`、`logs/pytest-full-final.txt` |
| 15 条原 skip 显式 nodeid 重跑 | **15 passed**（0 skipped） | `logs/pytest-15-nodeids-after.txt` |
| 受影响两文件 | **24 passed**（原 9 passed + 15 skipped） | 见上 / 复跑 |
| 反向验证 A：`AGENT_EVAL_ROOT`→不存在 + 无同级 + 无 bundle | **9 passed, 15 skipped**（仍 skip，不误跑） | `logs/pytest-failclosed-envbad-nobundle.txt` |
| 反向验证 B：无同级 + 无 bundle（不设 env） | **9 passed, 15 skipped** | `logs/pytest-failclosed-nobundle.txt` |
| 反向验证 C：CLI 同级 + bundle 全落空 | `exit=2` + `agent-eval dataset not found under …` | `logs/cli-failclosed.txt` |
| 正常回退：CLI 走 bundle | `exit=0`，`report.json.dataset.root` = bundle tree | `logs/cli-fallback.txt` |
| `Test-Path agent开发项目\agent-eval-v1` | **False**（改造前后都是 False） | `logs/paths-check.txt` |

> 关于 **810 vs 791**：791 = 归因快照时的 776 passed + 15 skipped。此后另有工作包在同一棵树上
> **追加了 19 条测试**（与本次改动无关，详见第六节对账）。本次改动只动 3 个文件、**未增删任何用例**
> （两个受影响文件收集数仍是 24）。

## 二、根因（与 `_wp2_e193/skip-attribution.md` 一致）

`eval/gate.py` 与两个测试文件把只读数据产物 `agent-eval-v1` 硬编码在**仓库外同级目录**：

- `eval/gate.py:50`（改前）`DEFAULT_DATASET = REPO / "agent-eval-v1"`
- `tests/test_gate.py:26-27`（改前）`PERFECT` / `FLAWED` 两套 `runs/.../raw.jsonl`
- `tests/test_slo.py:28`（改前）`PERFECT`

该同级目录在本机**不存在**（也不应该新建）；产物实际在
`harness-v1/deploy/bundle/tree/agent-eval-v1/`（两套 raw.jsonl 各 110 行、`data/`、`graders.py`、`common.py`）。
`tests/test_gate.py` 的模块级 `pytestmark` 一处开关连带 14 条，`test_slo.py` 1 条，合计 15 条 skip。

## 三、实现：三级回退

`eval/gate.py` 新增 `agent_eval_candidates()` / `resolve_agent_eval_root()`，`DEFAULT_DATASET` 由它解析：

| 优先级 | 候选 | 说明 |
|---|---|---|
| 1 | `$AGENT_EVAL_ROOT` | CI / 临时只读副本；**只接受存在的目录**，写错则继续回退（见 `logs/env-priority.txt`） |
| 2 | `REPO / "agent-eval-v1"` | 保留旧行为（同级项目目录，存在时仍然优先于 bundle） |
| 3 | `HARNESS / "deploy/bundle/tree/agent-eval-v1"` | 仓内打包产物（只读） |

- 返回**第一个 `is_dir()` 的候选**；三个都不可用时返回**第一候选**（不存在），
  因此 `load_dataset` 抛 `GateConfigError` → CLI 退出码 2；测试的 `skipif` 照旧 skip。
- 函数**只做路径判断**，不 `mkdir`、不复制、不写盘 —— 不会凭空造出 `agent-eval-v1`。
- 两个测试文件的 `PERFECT`/`FLAWED` 常量改走 `gate.resolve_agent_eval_root()`，
  **skip 标记原样保留**（只是判定路径变了）。

## 四、改了哪几处（3 个文件，+49/−6 行）

| 文件 | 位置 | 改动 |
|---|---|---|
| `eval/gate.py` | 53–86 | 新增 `AGENT_EVAL_ENV`、`BUNDLE_AGENT_EVAL`、`agent_eval_candidates()`、`resolve_agent_eval_root()`；`DEFAULT_DATASET` 改由解析函数决定 |
| `tests/test_gate.py` | 25–31 | 删掉硬编码 `REPO`；`PERFECT`/`FLAWED` 改用 `gate.resolve_agent_eval_root()`；第 33 行 `pytestmark` skipif 不动 |
| `tests/test_slo.py` | 27–31 | 删掉硬编码 `REPO`；`PERFECT` 改用 `gate.resolve_agent_eval_root()`；第 167 行 skipif 不动 |

完整改动见 `changes.diff`；改前原件在 `backup/`（含 SHA256 见 `logs/env-and-hashes.txt`）。

## 五、验收原始输出（摘录）

### 1) 全量

```
$env:PYTHONPATH="src"; python -m pytest -q
........................................................................ [ 97%]
..................                                                       [100%]
810 passed in 101.57s (0:01:41)
```

最终代码再复跑一次（删掉两处无用 `REPO` 之后）：

```
$env:PYTHONPATH="src"; python -m pytest -q
..................                                                       [100%]
810 passed in 85.02s (0:01:25)
```

（两次均无 `skipped` / `failed` / `error` 字样；完整输出见 `logs/pytest-full-after.txt` 与 `logs/pytest-full-final.txt`）

### 2) 15 条原 skip 逐条通过

```
$ python -m pytest <15 个原 skip 的 nodeid> -q -v
collected 15 items
tests\test_gate.py ..............                                        [ 93%]
tests\test_slo.py .                                                      [100%]
============================= 15 passed in 1.24s ==============================
```

### 3) 反向验证：回退链全落空 → 仍 skip（不误跑）

做法：把 `src/tests/eval/policy/pytest.ini` 复制到 `_wp9_skip/failclosed/harness-v1`（**不含 `deploy/`**，
父目录**不含** `agent-eval-v1`），并在该副本里把 `AGENT_EVAL_ROOT` 指向不存在的目录：

```
$ python -m pytest tests/test_gate.py tests/test_slo.py -q -rs
ssssssssssssss.........s                                                 [100%]
SKIPPED [1] tests\test_gate.py:86: agent-eval-v1 固定预测集缺失（只读依赖）
...
SKIPPED [1] tests\test_slo.py:167: agent-eval-v1 mock run 不存在
9 passed, 15 skipped in 0.50s
副本 deploy 存在 = False     副本同级 agent-eval-v1 存在 = False
```

同场景下 CLI 同样 fail-closed：

```
[gate] CONFIG ERROR: agent-eval dataset not found under ...\_wp9_skip\__no_such_dataset__
exit=2
```

副本已删除（避免仓库里留一份重复源码），可用 `failclosed_repro.ps1` 一键复现：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\_wp9_skip\failclosed_repro.ps1
```

### 4) 只读核查

- `deploy/bundle/tree/agent-eval-v1` 内 `__pycache__` 目录数 = **0**，今日被修改文件数 = **0**
  （`gate.py` 在导入数据集前设 `sys.dont_write_bytecode = True`）。
- `agent开发项目\agent-eval-v1` 始终不存在（`Test-Path` = **False**）。

## 六、810 与 791 的对账（为什么不是恰好 791）

归因快照（`_wp2_e193/skip-attribution.md`，写于 21:39:54）之后，同一棵树上另有工作包继续追加测试：

| 时间 | 证据 | 收集总数 | 结果 |
|---|---|---|---|
| 20:25:08 | `_wp8_e199/pytest-full4.log` | 791 | 776 passed + 15 skipped ← 归因基线 |
| 21:42:42 | `_wp9_a2/logs/pytest-full.log` | 800 | 785 passed + 15 skipped（+9 条新测试） |
| 21:49:58 | `_wp9_skip/logs/pytest-full-after.txt` | **810** | **810 passed + 0 skipped**（+10 条新测试，如 `tests/test_ai_marking.py` 创建于 21:43:06，含 10 个 test 函数） |
| 21:56 | `_wp9_skip/logs/pytest-full-final.txt` | **810** | **810 passed + 0 skipped**（最终代码复跑，同结果） |

即：**791 + 9 + 10 = 810**，15 条 skip 已全部并入 passed；本次改动未增删用例，
因此在 21:39 的树状态下等价结果为 **791 passed / 0 skipped**。
若要把 810 压回 791，只能回退别人新增的 19 条测试——不属于本任务范围。

## 七、复核命令（可直接粘贴）

```powershell
cd "C:\Users\ASUS\Desktop\agent开发项目\harness-v1"

# 1) 全量（期望 0 skipped / 0 failed）
$env:PYTHONPATH="src"; python -m pytest -q

# 2) 只跑受影响的 15 条（期望 15 passed, 0 skipped）
$env:PYTHONPATH="src"; python -m pytest tests/test_gate.py tests/test_slo.py -q -rs

# 3) 解析结果应指向 bundle（而不是同级目录）
$env:PYTHONPATH="src"; python -c "import sys;sys.path.insert(0,'eval');import gate;print(gate.DEFAULT_DATASET);print([str(c) for c in gate.agent_eval_candidates()])"

# 4) 反向 fail-closed（期望 9 passed, 15 skipped）
powershell -NoProfile -ExecutionPolicy Bypass -File .\_wp9_skip\failclosed_repro.ps1

# 5) 不应存在的同级目录（期望 False）
Test-Path "C:\Users\ASUS\Desktop\agent开发项目\agent-eval-v1"
```

## 八、边界与残留

- `deploy/bundle/tree/**` 全程只读，未改一个字节。
- `deploy/bundle/tree/harness-v1/tests/{test_gate,test_slo}.py` 里仍是**旧快照**代码（bundle 产物，
  按约束不动）；下次 `build_bundle.py` 重建时会自然带上新代码。
- 范围外残留（与这 15 条 skip 无关，本次未改）：`eval/run_latency_eval.py:46`、
  `experiments/m-eval/arms/*.py` 仍硬编码 `REPO/agent-eval-v1`；它们不是测试项，
  需要时可用同一 `resolve_agent_eval_root()` 收编。
- `backup/` 内另存了 `eval/runs/latest/report.{json,md}` 的改前快照
  （全量测试会重写该目录，属测试运行产物）。
