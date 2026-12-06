# L1/L2 插件审计缺口分析（A2 ①）

日期：2026-11-30 · 范围：`dsh/`、`plugins/gov-*`、`scenarios/dsh_generator.py` · 不改断言、不改评测集

## 0. 结论（先说）

**插件一直是"激活"的，缺的是"审计落盘"。**

`@gov/pre-execute`（L1）与 `@gov/approval`（L2）在 E199 的 7 个 DSH 会话里**都挂上了**，
只是它们的审计路径是**相对路径**：`DSHGenerator.run_dir` 原样保存了 e2e 的
`--out runs/e2e/e199-dsh`，于是

```
GOV_EXEC_AUDIT_PATH    = runs\e2e\e199-dsh\e199-dsh-01\exec-audit.ndjson
GOV_APPROVAL_AUDIT_PATH= runs\e2e\e199-dsh\e199-dsh-01\approval-audit.ndjson
```

而 DSH 子进程的 cwd 是**仓库父目录** `C:\Users\ASUS\Desktop\agent开发项目`
（`dsh/run_task.py::DEFAULT_CWD`，与 `run_obs.ps1` 一致）。相对路径在那里解析成
不存在的目录 → 插件 `fs.appendFileSync` 抛 `ENOENT` → 插件自己 `catch {}` 吞掉 →
两个审计文件**一个都没生成**，`obs` 因此 `kind[approval]=0`。

所以：**不需要改 profile、不需要改 `setup_home.py` 的激活逻辑**（`--check` 全 unchanged）。
要改的是"审计路径必须是绝对路径"，外加"审计写失败必须出声"。

## 1. 逐层排查（每条都留了可复现命令）

| # | 假设 | 检查 | 结果 |
|---|---|---|---|
| 1 | profile 没加载插件条目 | `--dump-config`（见 §2） | ❌ 排除：条目在，且在最后 `insert` |
| 2 | `setup_home.py` 没把插件复制进 home | `python dsh\setup_home.py --check` | ❌ 排除：`@gov/{pre-execute,approval,shared}` 全 `unchanged`（与 `plugins/` 逐字节一致） |
| 3 | 插件 ESM 加载失败（语法/解析） | `node -e "import('file:///…/pre-execute/lib/index.js')"` | ❌ 排除：两个包都 `OK`，导出 `apply`/`name` |
| 4 | 插件挂载机制本身坏了（版本/API 变更） | 离线挂载冒烟（§3，无 GPU） | ❌ 排除：两个插件都写出 `plugin-mounted` |
| 5 | **审计路径不可写** | E199 `meta.json` 的 `run_dir` + 插件 `catch {}` | ✅ **真因** |

### 关键证据：E199 与 11-27 的 `run_dir` 形态不同

```
# 2026-11-27 跑通的 run（exec-audit 30533 字节、approval-audit 2569 字节）
runs\e2e\chk-dsh-01\dsh\S1-initial-05\meta.json  → "run_dir": "C:\\Users\\ASUS\\Desktop\\agent开发项目\\harness-v1\\runs\\e2e\\chk-dsh-01"   # 绝对
runs\e2e\d3-dsh-001\…\meta.json                  → 绝对

# 2026-11-30 E199（两个审计文件都不存在）
runs\e2e\e199-dsh\e199-dsh-01\dsh\S2-initial-01\meta.json → "run_dir": "runs\\e2e\\e199-dsh\\e199-dsh-01"                                    # 相对
```

同一批 `GOV_*` 变量在两次 run 的 `meta.env_keys` 里**完全一致**（16 个键，含
`GOV_EXEC_AUDIT_PATH`/`GOV_APPROVAL_AUDIT_PATH`），差别只在值是不是绝对路径。

> 顺带解释了为什么 `mcp-links.ndjson` 没丢：`BIZ_LINKS_PATH` 是交给 **MCP 子进程**的，
> 它的 cwd 是 `harness-v1`（profile 里 `cwd:` 写死），相对路径恰好落在正确位置。
> 只有 DSH **主进程**（cwd=父目录）写的那两个审计文件落空 —— 这就是"一半证据在、一半没了"。

## 2. `--dump-config` 实测（本条顺带纠正 `dsh/README.md` §9）

`README.md` §9 说"`--dump-config` 在安装版上静默不输出（`--dump-default-config` 正常）"。
**2026-11-30 实测它正常输出**（16 420 字节完整配置）——之前"静默"大概率是
`Start-Process -ArgumentList` 没给 `<app.asar>\…\cli.js` 加引号，路径被空格截断，
子进程报 `Cannot find module 'C:\Users\ASUS\AppData\Local\Programs\DeepSeek'` 就退了。

正确姿势（PowerShell）：
```powershell
$env:DSH_HOME = "…\harness-v1\dsh\dsh-home"; $env:ELECTRON_RUN_AS_NODE = "1"
$exe = "C:\Users\ASUS\AppData\Local\Programs\DeepSeek Harness\DeepSeek Harness.exe"
$cli = "C:\Users\ASUS\AppData\Local\Programs\DeepSeek Harness\resources\app.asar\dsh\node_modules\@deepseek-ai\dsh-desktop-host\lib\cli.js"
$a = '--expose-internals "' + $cli + '" --profile biz --dump-config'   # <- cli 必须自己带引号
Start-Process -FilePath $exe -ArgumentList $a -NoNewWindow -Wait -RedirectStandardOutput out.yml
```

输出尾部（证据）：
```yaml
- id: gov-pre-execute
  name: '@gov/pre-execute'
- id: gov-approval
  name: '@gov/approval'
```

## 3. 离线挂载冒烟（不需要 GPU / 不需要 vLLM）

`_wp9_a2\smoke_mount.ps1`：把生产 profile **复制**成 `_wp9_a2\smoke\home\profiles\smoke`，
只改两处（`baseURL` → 死端口 `127.0.0.1:6099`，session root → smoke 目录），
GOV_* env 与 `DSHGenerator._env()` 同值。

原理：插件的 `apply()` 在任何 LLM 请求之前执行，第一件事就是写 `plugin-mounted`，
所以模型必然 `TRANSPORT` 失败，但**挂载结果照样可观测**。

```powershell
powershell -NoProfile -File _wp9_a2\smoke_mount.ps1        # 正向
powershell -NoProfile -File _wp9_a2\smoke_mount.ps1 -BadAuditDir   # 负向（审计目录不存在）
```

正向（`_wp9_a2\smoke\audit\`）：
```json
{"event":"plugin-mounted","pid":35856,…,"audit_path":"…\\_wp9_a2\\smoke\\audit\\exec-audit.ndjson",…}
{"event":"plugin-mounted","exec_layer":"approval",…}
```
两侧都是 `PRESENT`，DSH 侧 stderr 只有模型连接错误。

负向（修前静默 / 修后出声）：
```
[gov/pre-execute] audit write failed (…\missing-dir\exec-audit.ndjson): ENOENT: no such file or directory, …
[gov/approval]    audit write failed (…\missing-dir\approval-audit.ndjson): ENOENT: no such file or directory, …
```
—— 这就是 E199 当时的真实形态（目录不存在 → ENOENT），只是当时被 `catch {}` 吞了。

## 4. 改了什么（完整 diff：`_wp9_a2\patch.diff`）

| 文件 | 改动 | 为什么 |
|---|---|---|
| `scenarios/dsh_generator.py` | `self.run_dir = Path(run_dir).resolve()` | 审计路径不再受"调用方 cwd ≠ 子进程 cwd"影响；这是唯一的**行为修复** |
| `plugins/gov-pre-execute/lib/index.js` | `catch {}` → 首次失败打一行 `console.error`（仍不抛） | 让"审计写不进去"可见，杜绝同类静默丢证据 |
| `plugins/gov-approval/lib/index.js` | 同上 | 同上 |
| `tests/test_dsh_generator.py` | 新增 `test_relative_run_dir_yields_absolute_audit_paths` | 锁死回归（相对 `run_dir` → 4 个 env 全绝对） |
| `dsh/setup_home.py` / `dsh/profile/cordis.patch.yml` | **未改**（无漂移） | 激活链路本来就对；改它是错的方向 |

插件改动已同步进 home：`python dsh\setup_home.py` → `copied …@gov\pre-execute`、`copied …@gov\approval`。
插件自带 JS 测试全绿：`gov-pre-execute` 76 passed / `gov-approval` 18 passed / `gov-shared` OK。

## 5. 需要 GPU 才能验的条目（等 lead 放行）

> 前提：隧道 6017 + Pacer 6020 + 远端 vLLM 可用。以下 5 条**只能**真跑 e2e 才成立。

1. **重跑 e2e**（`--engine dsh`，绝对 `--out`）：
   ```powershell
   cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1
   python scenarios\e2e\run_e2e.py --scenario all --engine dsh --out runs/e2e/a2-dsh --run-id a2-dsh-01
   ```
   期望：`runs/e2e/a2-dsh/a2-dsh-01/exec-audit.ndjson`（≥ 7 个 `plugin-mounted` + 每个工具调用一行）
   与 `approval-audit.ndjson`（7 行 `plugin-mounted`）**都生成**；5 条 D3 断言仍 PASS。
2. **obs ingest**：`exec-audit` 让 `tool` span 带上真实 `session_id`/`call_id`（join 更硬）。
3. **`kind[approval] ≥ 1`**：`check_obs` 的 FAIL → PASS。
   注意口径诚实性：策略里 3 个业务写工具是 `allow`，**不会**产生审批请求，所以 approval span
   来自 `plugin-mounted`（`name=l2`、`unattributed=true`），与 11-27 跑通的 run 同形态
   （那批 `approval-audit.ndjson` 也只有 `plugin-mounted`）。**不要**为了"有真审批"去改策略。
4. **`check_obs --require-links` 从 FAIL 转 PASS**：
   ```powershell
   python obs\ingest.py --run-dir runs/e2e/a2-dsh/a2-dsh-01 --db _wp9_a2\obs-a2.db --namespace e199
   python scripts\check_obs.py --db _wp9_a2\obs-a2.db --assert --require-links `
          --chain-audit runs/e2e/a2-dsh/a2-dsh-01/runtime/audit.jsonl `
          --chain-review runs/e2e/a2-dsh/a2-dsh-01/runtime/review_audit.jsonl
   ```
5. **S1 产物首行 `#`**（对应 A2 ②，见 `A2-REPORT.md`）：
   ```powershell
   python _wp8_e199\check_readability.py runs/e2e/a2-dsh/a2-dsh-01
   ```
   期望 S1 的 draft/final 从 FAIL 转 PASS（`# 政策法规问答` 首行）。

## 6. 复核命令（不需要 GPU 的部分，现在就能跑）

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1; $env:PYTHONPATH='src'
python dsh\setup_home.py --check                                   # 期望全 unchanged / ok=True
python -m pytest tests/test_dsh_generator.py -q                    # 含新增回归
powershell -NoProfile -File _wp9_a2\smoke_mount.ps1                # 期望两侧 PRESENT
powershell -NoProfile -File _wp9_a2\smoke_mount.ps1 -BadAuditDir   # 期望两行 audit write failed
```
