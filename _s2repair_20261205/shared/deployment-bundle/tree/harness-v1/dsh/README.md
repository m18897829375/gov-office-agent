# D3：DSH headless 驱动（`dsh/`）

本目录是 **DSH（DeepSeek Harness）headless 的 Python 侧接线**：一个隔离 home/profile、
唯一的启动入口、evidence 落盘、以及自检部署脚本。业务内容生成在
`scenarios/dsh_generator.py`（`DSHGenerator`），本目录不 import `scenarios/**`。

```
dsh/
  run_task.py              # 唯一启动入口：run(prompt, ...) -> 证据 dict
  setup_home.py            # 幂等部署 dsh-home + 派生 DSH 侧策略（--home 可换目标）
  profile/cordis.patch.yml # profile 模板（单一来源；setup_home 逐字节复制到 home）
  policy.dsh.rules.json    # setup_home 生成（仓库 policy 的 MCP 前缀映射版）
  dsh-home/                # 隔离 DSH_HOME（不动 ~/.dsh）
    profiles/biz/{cordis.yml,package.json,cordis.patch.yml,node_modules/@gov/*}
    sessions/              # 默认 session root（GOV_DSH_SESSION_ROOT 可覆盖）
```

模板里**没有宿主机绝对路径**：运行期路径全部由 `!!js process.env.GOV_DSH_*` 求值
（见 §1.5）。

---

## 1. 部署（幂等，可重复跑）

```powershell
# 在仓库根（harness-v1）执行；路径全部按“当前仓库”派生，不含宿主机用户名
python dsh\setup_home.py                  # 部署 / 修复漂移（默认 dsh/dsh-home）
python dsh\setup_home.py --check          # 只检查（有漂移 exit 1）
python dsh\setup_home.py --json           # 机器可读摘要（含模板/副本 sha256）

# 离线包换机 / 装到别处：显式给 home 目标，或用 GOV_DSH_HOME 表达默认值
python dsh\setup_home.py --home D:\gov\dsh-home
$env:GOV_DSH_HOME = "D:\gov\dsh-home"; python dsh\setup_home.py
```

`setup_home.py` 做四件事：

1. `dsh-home/profiles/biz/{cordis.yml,package.json}`：缺则写、漂移则覆盖；
2. `dsh-home/profiles/biz/cordis.patch.yml` ← `dsh/profile/cordis.patch.yml`
   **逐字节**同步（模板是单一来源，home 里那份才是运行期生效的）；
3. `dsh-home/profiles/biz/node_modules/@gov/{pre-execute,approval,shared}`
   ← `plugins/gov-*`（**复制**，不建符号链接、不手工改；按内容摘要判断是否重拷）；
4. `dsh/policy.dsh.rules.json` ← 仓库 `policy/policy.rules.json` 派生（见 §5）。

> **模板不渲染**：`cordis.patch.yml` 里没有任何宿主机绝对路径，路径全部是
> `!!js process.env.GOV_DSH_*` 表达式，**运行期**求值。所以 `--home` 换到任何目录都是
> 同一次「逐字节复制」，`--check` 也按同一份模板字节比较——部署动作和检查判据同源。

## 1.5 环境变量：`GOV_DSH_*` 与宿主 `DSH_*` 的区别

| 变量 | 谁读 | 含义 | 缺省 |
| --- | --- | --- | --- |
| `GOV_DSH_HOME` | `run_task`、`setup_home`、`scenarios/dsh_generator` | 业务隔离 home | 仓库相对 `dsh/dsh-home` |
| `GOV_DSH_EXE` | `run_task`、`dsh_generator` | DSH 可执行文件 | 标准安装候选（`%LOCALAPPDATA%\Programs\DeepSeek Harness`、`/opt/deepseek-harness` 等），见 §2 |
| `GOV_DSH_CLI` | 同上 | `cli.js` 路径 | 由 exe 安装根派生 `<root>/resources/app.asar/dsh/node_modules/@deepseek-ai/dsh-desktop-host/lib/cli.js` |
| `GOV_DSH_PYTHON` | `run_task`、`dsh_generator` | 跑业务 MCP 服务器的解释器 | `sys.executable`（注入进 DSH 的子进程 env） |
| `GOV_DSH_API_BASE` | `dsh_generator` | 业务 API base | `GOV_ENGINE_BASE_URL` → `http://127.0.0.1:6017` |
| `GOV_DSH_REPO` | profile `!!js` 表达式 | 仓库根（`mcp/business_server.py` 所在） | `run_task` 注入本仓库绝对路径 |
| `GOV_DSH_SESSION_ROOT` | profile `!!js` + `run_task` 定位 | 会话 JSONL 根 | `<GOV_DSH_HOME>/sessions` |

**为什么不用裸 `DSH_*`**：`DSH_HOME` / `DSH_PROFILE` 是**宿主 DSH 运行时自己**的变量
（本机在桌面版 GUI 里是 `DSH_HOME=%USERPROFILE%\.dsh`、`DSH_PROFILE=desktop`）。若产品
进程沿用这两个名字，就会把宿主 home 当业务 home 用 → profile `biz` 找不到、会话写进
用户目录。所以：

- 业务侧只用 `GOV_DSH_*`；`run_task` 给**子进程**设 `DSH_HOME` 也只在子进程 env 里
  （指向隔离 home），**从不改宿主进程的 `DSH_HOME`**；
- `DSH_EXE` / `DSH_CLI` 只作为旧名**兼容读取**（`GOV_DSH_EXE` 优先）；
- 坑位记录：`deploy/gov.env.example` 里的 `GOV_DSH_PROFILE` 是**供应链闸门的 profile
  patch 文件路径**（既有语义），不是 profile 名；profile 名走 `--dsh-profile`（默认
  `biz`）。

## 2. 起法（唯一验证过的形态）

```powershell
$repo = $PWD.Path                       # harness-v1（本机为 <...>\agent开发项目\harness-v1）
$env:DSH_HOME = Join-Path $repo "dsh\dsh-home"   # 只影响本次启动的进程
$env:MOE_A3B_API_KEY = "local-vllm-none"
$env:ELECTRON_RUN_AS_NODE = "1"
# exe / cli 优先从 env 解析；不设则按标准安装位置探测（见 §1.5 与 run_task.install_roots）
$env:GOV_DSH_EXE = Join-Path $env:LOCALAPPDATA "Programs\DeepSeek Harness\DeepSeek Harness.exe"
$env:GOV_DSH_CLI = Join-Path $env:LOCALAPPDATA "Programs\DeepSeek Harness\resources\app.asar\dsh\node_modules\@deepseek-ai\dsh-desktop-host\lib\cli.js"
# profile 的 !!js 路径表达式读这几个变量（run_task 会自动注入，这里手工起时给一份）
$env:GOV_DSH_REPO = $repo
$env:GOV_DSH_SESSION_ROOT = Join-Path $repo "dsh\dsh-home\sessions"
$env:GOV_DSH_PYTHON = (Get-Command python).Source
& $env:GOV_DSH_EXE --expose-internals $env:GOV_DSH_CLI --profile biz --json `
       --permission-mode workspace-write --approval-policy ask
# stdin = 任务文本（UTF-8，写完关闭）；stdout = JSONL 事件流；stderr = 诊断
```

`dsh/run_task.py` 把这套形态固化成 `run()`（并用 `subprocess.Popen` 列表参数，
Windows 自己加引号；`CREATE_NO_WINDOW` 不弹控制台）：

```python
from dsh.run_task import run
result = run(prompt, run_dir="runs/e2e/d3-dsh-001", task_id="S2-initial-01",
             timeout_s=180, extra_env={"DSH_BIZ_API_BASE": "http://127.0.0.1:PORT"})
# result = {exit_code, timed_out, elapsed_s, session_id, events_path, session_path,
#           events, tool_calls, stderr_path, prompt_path, meta_path, meta, ...}
```

命令行（`--prompt-file` 读 UTF-8 任务文本；`--exe`/`--cli` 可临时指定本体）：

```powershell
python dsh\run_task.py --prompt-file X --run-dir Y --task-id Z --timeout 180
```

- **cwd** 固定仓库**父目录**（`run_task.DEFAULT_CWD = ROOT.parent`，与
  `experiments/n-obs/scripts/run_obs.ps1` 一致；session 目录按 cwd 分桶）。
- `DSH_HOME` 覆盖成 `dsh/dsh-home`（子进程 env），**不碰宿主 `~/.dsh`**；
  `GOV_DSH_HOME/REPO/PYTHON/SESSION_ROOT` 一并注入，profile 的 `!!js` 表达式据此求值。
- `exe` / `cli` 解析顺序：显式参数 → `GOV_DSH_EXE`/`GOV_DSH_CLI` → `DSH_EXE`/`DSH_CLI`
  （旧名兼容）→ 标准安装候选（`LOCALAPPDATA/Programs/DeepSeek Harness`、
  `ProgramFiles`、`/opt/deepseek-harness`、`/usr/lib/deepseek-harness`、
  `~/.local/share/deepseek-harness`）。都找不到时不会真的 spawn（`_execute` 在
  `is_file()` 处停下），`launch_error` 写明该设哪个变量与试过哪些路径
  （`exit_code=-1`），**不静默换别的程序**；`meta.dsh_exe_error` 同源留痕。
- `MOE_A3B_API_KEY` 只是给 vLLM 占位（route 在 profile 里写死 6017 / `moe-a3b`）。
- 显式清掉 `DSH_TELEMETRY_OTLP_URL`（离线）。

### 退出码表

| 情况 | `exit_code` | `timed_out` | `run()` 返回 | 上层（`DSHGenerator`） |
| --- | --- | --- | --- | --- |
| 正常 | `0` | `false` | 证据齐全 | 解析 `tool_result` → 回读 revision |
| DSH 失败 | 非 `0`（实测 1） | `false` | 仍返回证据（stdout/stderr 都落盘） | `GenerationError` → API 502 |
| 超时 | 原进程退出码（Windows kill 后为 1） | `true` | 仍返回已读到的 stdout | `GenerationError` → API 502 |
| 启动失败（exe 解析不到 / 文件不存在等） | `-1` | `false` | `launch_error` 非空（含该设的 env 与试过的路径） | `GenerationError` |

`dsh/run_task.py` 的命令行入口在此基础上映射：`0` 正常 / `1` DSH 非 0 / `2` 启动失败 /
`124` 超时。**超时不算进任何工具耗时**：`elapsed_s` 只记本次会话，工具耗时只从
业务写工具自己的 `latency_ms` / `tool_calls` / 轨迹取。

## 3. `--json` 事件解析口径

stdout 每行一个 JSON 对象（实测，无时间戳；`session.v4.jsonl` 才有 `seq/time`）：

```json
{"type":"session","sessionId":"session-0c65…","cwd":"…"}
{"type":"status","phase":"turn_start","turn":1}
{"type":"status","phase":"step_start","turn":1,"step":1}
{"type":"tool_call","callId":"chatcmpl-tool-…","tool":"mcp__business__biz_draft_write","input":{…}}
{"type":"tool_result","callId":"chatcmpl-tool-…","status":"completed","result":"…"}
{"type":"text","text":"…"}
{"type":"final","reason":"completed"}
```

`run_task` 的口径：

- `events` = 能 `json.loads` 成对象的行；`event_lines` = **非空行数**（含非 JSON 行），
  因此 `event_lines >= len(events) >= tool_calls` 本身是"`--json` 没丢事件"的证据；
- `tool_calls` = `type=="tool_call"` 的条数（不做任何去重/估算）；
- `session_id` = 第一个 `type=="session"` 的 `sessionId`；
- `tool_result.result` 可能是 JSON 字符串 / `[{"type":"text","text":"<json>"}]` / 对象，
  `scenarios.dsh_generator.tool_results()` 三种都能归一成 MCP 返回的 dict。

DSH 把 MCP 工具暴露成 **`mcp__<serverName>__<toolName>`**（实测；本 profile 的
`serverName: business` → `mcp__business__biz_draft_write`），业务工具内部再映射回
协议名 `biz.draft.write`。`_dsh` 参数原样透传给 MCP 服务器。

## 4. session JSONL 定位规则

- 位置：`<session-persistence-jsonl.root>/<workspace-key>/session-<id>/session.v4.jsonl`。
- root 的**唯一口径**是 `run_task.resolve_session_root()`，顺序：
  显式 `session_root` 参数 → `GOV_DSH_SESSION_ROOT` → profile 里**字面**的
  `session-persistence-jsonl.root` → `<GOV_DSH_HOME>/sessions`。
  profile 模板写的是 `!!js process.env.GOV_DSH_SESSION_ROOT ?? (process.env.GOV_DSH_HOME || 'dsh/dsh-home') + '/sessions'`，
  运行期由 DSH Loader 求值；`run_task` 会把**同一个绝对路径**注入子进程 env，所以
  “DSH 写在哪”与“`run_task` 去哪找”不可能分叉。`profile_session_root()` 遇到 `!!js`
  表达式返回 `None`（Python 不猜 JS），由上面的顺序回落。
- `run_task` 再
  `glob("**/session-<sessionId>/session.v4.jsonl")`：
  **恰好 1 个命中**才复制成 `<run_dir>/dsh/<label>/session.v4.jsonl`；
  0 个或多个 → `session_path=None`、`meta.session_locate_error` 写原因（**不伪造**）。
- 会话文件里的 `assistant/message` 带 `usage:{inputTokens,outputTokens,totalTokens}`、
  事件带 `seq/time`(ms)，可用于回填 LLM 侧耗时/用量（D4 用）。

## 5. 已知断链与补法（重要）

**MCP 协议本身没有 DSH 的 `callId`**：业务服务器只看到自己收到的参数。所以：

- `mcp/business_server.py` 的每个业务工具都接受可选 `_dsh={"session_id","call_id"}`，
  写工具把它记进 `mcp-links.ndjson`（`join_kind=exact`，两者都非空才是 exact）；
- `args_digest` = `sha256(canonical_json(去掉 `_` 前缀键的参数))`，DSH 侧 `tool_call.input`
  用同样算法算出 digest，于是 **DSH 事件 ↔ MCP links ↔ 网关 `tool_calls`** 三方可以
  用 `(args_digest, dsh_call_id)` 精确 join；
- 本 profile 的 prompt 契约把 `_dsh` 写死成 `{"session_id": <会话令牌>, "call_id": "<task_id>:r<rev>"}`，
  并要求**每一次写工具调用都带上**（`dsh_generator._CONTRACT_HEAD`）。缺 `_dsh` 时
  MCP 只记 `heuristic`，**不会静默当 exact**。

另一处天然断链：**S1/S3 的 MCP 写工具只承载 `content`（没有 `output` 字段）**。
DSH 路径的正文按场景契约就是结构化输出（S1 严格 JSON、S3 严格 JSON、S2 正文），
所以 `ScenarioService.commit_draft(via_gateway=True)` 在调用方没给
`output`/`validation` 时用 `scenarios.validators` **按场景派生**再一起落库：
S1 的批准门禁读 `output.citation_check`，没有它任何 S1 都无法批准。派生失败
（比如正文不是 JSON）就**不产 output**，由门禁显式拒绝，绝不伪造 `citation_check`。

## 6. L1/L2 审计文件位置

| 层 | 文件 | 谁写 | 内容 |
| --- | --- | --- | --- |
| L1 `@gov/pre-execute` | `<run_dir>/exec-audit.ndjson` | `GOV_EXEC_AUDIT_PATH` | 每次工具调用一行：`session_id`/`call_id`/`tool`/`verdict`/`rule`/`args_digest`/`budget_used`/`gating` |
| L2 `@gov/approval` | `<run_dir>/approval-audit.ndjson` | `GOV_APPROVAL_AUDIT_PATH` | 每次 `approval/request` 一行 + 每次挂载一行 `plugin-mounted` |
| MCP 业务面 | `<run_dir>/mcp-links.ndjson` | `BIZ_LINKS_PATH` | 每个**写**工具调用一行（只读工具不写）：`tool`/`idempotency_key`/`args_digest`/`http_status`/`dsh_session_id`/`dsh_call_id`/`join_kind` |
| DSH 会话 | `<run_dir>/dsh/<label>/session.v4.jsonl` | DSH `session-persistence-jsonl` | 原始会话（`seq`/`time`/`usage`） |
| HTTP | `<run_dir>/http.ndjson` | D1 `HttpRecorder` | 每个请求一行（dsh 模式经真实 socket） |

插件的 env **由启动器设**（插件读 `process.env`；cordis 条目没有 env 字段）：

```
GOV_POLICY_JSON / GOV_APPROVAL_POLICY_JSON  -> dsh/policy.dsh.rules.json
GOV_SUBJECT_JSON                            -> {"roles":["clerk"],"clearance":"public","tenant_id":"t1","user_id":"clerk-01"}
GOV_EXEC_AUDIT_PATH / GOV_APPROVAL_AUDIT_PATH
GOV_MAX_TOOL_CALLS=50 / GOV_MAX_DENIES=8 / GOV_APPROVAL_TIMEOUT_MS=3000
GOV_APPROVAL_MODE=ask / GOV_DEFER_APPROVAL=1   # L1 判 require_approval 时交给 L2 answerer
```

`DSHGenerator` 会把它们与 `DSH_BIZ_*`（MCP 服务器 env，profile 里用
`!!js process.env.DSH_BIZ_* ?? '<默认>'` 读）一起放进 `extra_env`。

**为什么需要 `dsh/policy.dsh.rules.json`**：DSH 暴露的 MCP 工具名带
`mcp__business__` 前缀，而仓库 `policy/policy.rules.json` 的规则写的是协议名
`biz.draft.write`；名字不同 → L1 只会命中默认 `deny`，把 6 个业务工具全拒掉。
派生策略只做**前缀映射**（克隆 `tools` 元数据与规则，`deny-secret-any` 首规则、
`egress`、`defaults` 逐字段沿用），并用 `gov_harness.models.content_digest` 同一口径
重算 `policy_fingerprint`，另记 `derived_from.{policy,policy_fingerprint}`。
**`policy/**` 没被改**。

**L2 的现状（不要误读）**：仓库策略里 3 个业务写工具是 `allow`，`allow` 不经过
审批 seam，所以 `approval-audit.ndjson` 里通常只有每次会话的 `plugin-mounted`。
L2 是"已挂载的 answerer"：一旦策略给出 `require_approval`，L1 返回 `{kind:'ask'}`，
DSH 走审批 seam，L2 才按 `callId` 回连 L1 登记的 args 裁决（fail-closed；实测
`require_approval` → `no_human_approver` → reject）。

## 7. profile 内容要点（`dsh/profile/cordis.patch.yml`）

- 模型路由：`http://127.0.0.1:6017/v1`，provider/model 都是 `moe-a3b`；
- `session-persistence-jsonl.root` 用 `!!js` 表达式（`GOV_DSH_SESSION_ROOT` →
  `GOV_DSH_HOME + '/sessions'`），`compression: none`；
- **禁用所有无关原生工具**（fs/bash/pwsh/jobs/web/subagent/agent-team/workflow/ptc/
  plan-mode/todo/goal/skill/plugin-manager/working-directory…），只留业务 MCP 工具；
  另外关掉 `agent-instructions` 与 `skill`/`skill-filesystem`（不把宿主 AGENTS.md /
  技能目录注入业务会话）——实测会话里 `request/header.tools` 恰好是
  **6 个业务工具 + 3 个只读 MCP 资源工具**；
- 唯一 MCP：`serverName: business`、
  `command: !!js process.env.GOV_DSH_PYTHON ?? 'python'`、
  `args: [!!js (process.env.GOV_DSH_REPO || '.') + '/mcp/business_server.py']`、
  `cwd: !!js process.env.GOV_DSH_REPO ?? '.'`、
  业务 env 走 `!!js process.env.DSH_BIZ_* ?? '<默认>'`（默认值也由 `GOV_DSH_REPO` 派生）；
- 挂 `@gov/pre-execute` + `@gov/approval`（插件本体由 `setup_home.py` 复制）。

**可移植口径**：模板里**没有**宿主机绝对路径。`!!js` 由 DSH Loader 对 `config` 内的
每个值求值（`new Function("ctx","expr","with (ctx) { return eval(expr) }")`，见
`@deepseek-ai/cordis-plugin-loader`），所以 `??`、字符串拼接、`process.env` 都能用；
未注入任何 `GOV_DSH_*` 时回落到相对 **DSH 进程 cwd** 的仓库相对默认值
（`python` 从 PATH 取、`./mcp/business_server.py`、cwd `.`）。换机部署时给
`GOV_DSH_REPO/HOME/PYTHON` 即可，不用改 profile。

## 8. 与场景层的接线

`scenarios/dsh_generator.py::DSHGenerator`：

1. `POST /v1/scenarios/tasks/open` 开任务（拿到 `task_id`，避免让模型复制 5KB 输入）；
2. 拼 prompt = `scenarios.prompts/*` 的场景产出要求（复用 `render_prompt`）+ **DSH 工具契约**
   （`_dsh` 令牌、task_id、revision、assemble、逐步工具调用、禁止 `finalize`、只回 `DONE`）；
3. `dsh.run_task.run()` 跑一次会话；
4. 从 `tool_result` 解析 `task_id`（并校验与第 1 步一致）+ `GET` 读回 committed revision；
5. 返回 `GenerationResult(committed=True, task_id=…)` —— 服务层**不再二次落稿**。

任何一步失败 → `GenerationError`（API 502）。**不 fallback 到 real/mock，不伪造成功。**

e2e：

```powershell
python scenarios\e2e\run_e2e.py --scenario all --engine dsh --run-id d3-dsh-001
```

`--engine dsh` 用 **uvicorn 真实 socket + httpx**（MCP 服务器是独立进程，必须真端口），
外层仍包 D1 的 `HttpRecorder`；证据目录见 `scenarios/e2e/run_e2e.py` 顶部 docstring。
`--scenario` 只支持 `all`（v0；其它值 exit 2）。

## 8.5 顶层证据副本与 `--run-dir` 的取舍

`run_e2e.py --engine dsh` 会在运行根**额外**写两个只读副本（不合并、不改既有文件）：

- `<run>/review_audit.ndjson`：`runtime/review_audit.jsonl` 的逐字节副本（人审**单链**；
  合并视图 `audit.ndjson` 的 seq 交错，不能拿去做链校验），供任务书 §6.3 的
  `--review-audit <run>/review_audit.ndjson` 字面命令使用；
- `<run>/events.jsonl` 与 `<run>/session.jsonl`：**只在恰好一个 DSH 会话**时复制该会话的
  `dsh/<label>/events.jsonl` / `session.v4.jsonl`；多会话（本 e2e 固定 7 个）**不写**，
  改为在 `summary["dsh"]["top_level_note"]` 说明——**多会话合并成一个文件会丢 task 归属**，
  等于造假。多会话请用 `obs/ingest.py --run-dir <run>`（自动发现 `dsh/*/events.jsonl` 与
  `dsh/*/session.v4.jsonl`），或逐会话 `--events/--session`。

## 9. 已知边界（没做的事）

- **没有在 DSH 里做人工审批交互**：`--approval-policy ask` 已开，但策略里业务工具是
  `allow`，所以本链路没有"人工点允许"的用例；L2 answerer 只在 `require_approval` 时生效。
- **S1/S3 的 `draft.md`/`final.md` 是结构化 JSON**（S1 是 `{refused,answer,citations}`、
  S3 是 `{topics,decisions,action_items,attendees}`），因为 MCP 写工具只承载 `content`；
  人类可读的 `answer_md`/`minutes_md` 在派生出的 `output` 里。这是 D2 工具面的既有形状，
  D3 没有为了"好看"去改 `mcp/**`。
- **会话耗时只落在 `session.v4.jsonl`**，`run_task` 不把 `seq/time` 折算成 span；
  span/HTTP 注入留给 D4 的 `obs/` 侧。
- **`--dump-config` 在安装版上静默不输出**（`--dump-default-config` 正常），
  所以 profile 校验用"真跑一次 + 看 `request/header.tools` + 退出码"代替。
- DSH 子进程的 cwd 是仓库父目录；`session-*` 目录按 cwd 分桶，换 cwd 会换桶（定位仍然按 sessionId）。
- **安装位置解析只在 Windows 上实测过**：Linux 候选（`/opt/deepseek-harness`、
  `/usr/lib/deepseek-harness`、`~/.local/share/deepseek-harness`）是按布局写的**候选**，
  没有在 Linux 上真跑过；换机时最稳的做法是显式给 `GOV_DSH_EXE` / `GOV_DSH_CLI`
  （或 `run_task.py --exe/--cli`），别依赖探测。
- **cli.js 不做存在性校验**：它在 `app.asar` 里，`Path.is_file()` 看不到归档内部；路径错
  由 DSH 自己在 stderr 报错（`launch_error` 之外的失败按 DSH 非 0 处理）。
- `dsh/**` 已无宿主机绝对路径（`profile/`、`dsh-home/` 副本、`run_task.py` 都不含用户名）；
  `spike/**`、`experiments/**` 下的历史 profile 仍保留当时的绝对路径，**属存档，不在本轮范围**。
