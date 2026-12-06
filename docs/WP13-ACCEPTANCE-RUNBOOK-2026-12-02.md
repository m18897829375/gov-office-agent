# WP13 接入验收 Runbook（当前新环境，2026-12-02）

> 目标：验证昨晚的 B1–B3 成果（DSH 唯一运行时 + office profile/skills + 去步骤脚本 + 工作台会话面板）在当前新 GPU 环境可用。
> **硬要求：测试必须包含“项目 ↔ GPU”真实互动**，不允许用 `fixture` / `mock` / 直连 `real` 冒充。

## 0. 当前环境（已核对）

| 项 | 值 |
|---|---|
| 远端实例 | `ssh -p 39924 root@connect.westd.seetacloud.com`（RTX 3090 48G；驱动 595.91.07） |
| 引擎 | 本地 `6017` → 远端 vLLM 6017，`/v1/models` = `moe-a3b` |
| Pacer（可选） | 本地 `6020`，`/readyz` = 200 |
| DSH | `0.2.2-rc.5` |
| 项目业务 profile | `harness-v1\dsh\dsh-home` 的 `biz`（office 岗位） |
| Python | 3.11.8；工作目录 `C:\Users\ASUS\Desktop\agent开发项目\harness-v1` |

```powershell
$H = "C:\Users\ASUS\Desktop\agent开发项目\harness-v1"
$A = "$H\_wp13_accept"
$DshHome = "$H\dsh\dsh-home"
$Base = "http://127.0.0.1:6017"
$SshPort = 39924
$SshUserHost = "root@connect.westd.seetacloud.com"
$SshKey = "$env:USERPROFILE\.ssh\autodl_3090"
```

> 注意：`_envsetup-20261202-g1\dsh-home` 里是实验用 `dsh-moe-lab*` profile；本项目验收用的是 `harness-v1\dsh\dsh-home` 的 `biz`，不要混用。

## 1. 先做环境自检（不跑模型）

```powershell
cd $H

# 6017 通、模型名对
curl.exe -s -o NUL -w "health=%{http_code}`n" "$Base/health"
curl.exe -s "$Base/v1/models"

# DSH 版本
& "C:\Users\ASUS\AppData\Local\Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd" --version

# 远端 GPU 有卡、有显存占用（模型已加载）
ssh -i $SshKey -p $SshPort -o BatchMode=yes $SshUserHost "nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu --format=csv,noheader"

# 项目 profile 无漂移
$env:PYTHONPATH = "src"
python dsh\setup_home.py --check
```

通过标准：`health=200`、模型 `moe-a3b`、DSH `0.2.2-rc.5`、GPU 显存已占用（约 45,000 MiB）、`setup_home --check` 为 `ok=True`。

## 2. GPU 互动测试 A：DSH 三场景 e2e（必做）

### 2.1 先记录 GPU/引擎指标

```powershell
New-Item -ItemType Directory -Force -Path $A | Out-Null
curl.exe -s "$Base/metrics" > "$A\metrics-before.txt"
```

同时另开一个终端采样 GPU（测试期间看到 >0% 才算真互动）：

```powershell
ssh -i $SshKey -p $SshPort $SshUserHost "nvidia-smi --query-gpu=utilization.gpu,memory.used --format=csv,noheader -l 2"
# 测试结束后 Ctrl+C
```

### 2.2 跑真实 DSH 三场景

```powershell
cd $H
$env:PYTHONPATH = "src"

$runId = "accept-" + (Get-Date -Format "yyyyMMdd-HHmmss")
python scenarios\e2e\run_e2e.py `
  --engine dsh --scenario all `
  --out runs\e2e\accept-20261202 `
  --run-id $runId `
  --base-url $Base --model moe-a3b `
  --dsh-home $DshHome --dsh-profile biz --dsh-timeout 300

"exit=$LASTEXITCODE"
```

预期：约 150–180 s；`result=pass`；`assertions` 6 条全 `true`；`engine=dsh`、`mock=false`；7 个 DSH 会话；几十次工具调用。

### 2.3 记录指标增量（GPU 互动的硬证据）

```powershell
curl.exe -s "$Base/metrics" > "$A\metrics-after.txt"

function Val($file, $name) {
  $m = Get-Content $file | Where-Object { $_ -match ("^" + [regex]::Escape($name) + "\{") } | Select-Object -First 1
  if ($m) { [double](($m -split "\s+")[-1]) } else { $null }
}
foreach ($n in "vllm:prompt_tokens_total","vllm:generation_tokens_total","vllm:request_success_total") {
  $b = Val "$A\metrics-before.txt" $n
  $a = Val "$A\metrics-after.txt" $n
  "$n before=$b after=$a delta=$([math]::Round($a-$b,0))"
}
```

通过标准：三个增量都 **> 0**（本次实测：prompt +792,309、generation +7,358、request_success +63；GPU 采样 0% → 100%）。
若增量全 0，说明没有真正打到 GPU，本次测试无效。

### 2.4 检查产物

```powershell
$run = "$H\runs\e2e\accept-20261202\$runId"
$s = Get-Content "$run\summary.json" -Raw | ConvertFrom-Json
$s.result; $s.engine; $s.mock
$s.assertions | Format-Table name, ok -AutoSize
Get-ChildItem "$run\final" | Select-Object Name, Length
Get-ChildItem "$run\dsh" -Directory | Select-Object Name
```

## 3. GPU 互动测试 B：工作台会话面板（必做）

### 3.1 起服务（默认 DSH）

```powershell
cd $H
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$env:GOV_SCENARIO_RUN_ROOT = "$A\web-run-$stamp"
$out = "$A\web-server-$stamp.out.log"
$err = "$A\web-server-$stamp.err.log"

$p = Start-Process -FilePath python -ArgumentList @(
  "scripts\web_server.py","--port","3082","--engine","dsh",
  "--dsh-home",$DshHome,"--dsh-profile","biz","--dsh-timeout","300"
) -WorkingDirectory $H -PassThru -WindowStyle Hidden `
  -RedirectStandardOutput $out -RedirectStandardError $err

"pid=$($p.Id)"
Start-Sleep -Seconds 8
curl.exe -s -o NUL -w "web=%{http_code}`n" "http://127.0.0.1:3082/"
```

若 3082 被占用，换 3083，并把下面 `--base` 一起改。

### 3.2 浏览器等价 HTTP 走查（26 步 / 3 次 DSH 会话）

```powershell
python "$H\_wp13_b3\http_accept.py" --base "http://127.0.0.1:3082" --out "$A\b3-$stamp"
"exit=$LASTEXITCODE"
```

预期：`OK: B3 HTTP 走查通过`；`exit=0`；`http-accept.json` 里 `ok=true`、`steps=26`、`failures=[]`；3 个 DSH 会话；`final=rN`；join 100%；待审时改/加材料为 409。

### 3.3 手工看页面（可选）

浏览器打开 `http://127.0.0.1:3082`：

1. 右上角选 `clerk-01`；
2. 场景选 S2，勾「仅模型原文（不装配）」；
3. 创建后进任务详情，看「AI 会话」面板：会话/事件流/证据文件；
4. 「附件（文本材料）」加 `.md`；
5. 「继续修改」写指令，生成新 revision；
6. 待审时「继续修改/加材料」按钮应置灰（服务端 409 兜底）；
7. 切 `reviewer-01` 驳回；再切回起草人按意见改 → 提交；审核人批准；起草人定稿。

### 3.4 停服务

```powershell
Stop-Process -Id $p.Id -Force
```

## 4. 非 GPU 回归（建议）

```powershell
cd $H
$env:PYTHONPATH = "src"
cmd /c "python -m pytest tests -q > _wp13_accept\pytest-$(Get-Date -Format HHmmss).log 2>&1"
"exit=$LASTEXITCODE"
Get-Content (Get-ChildItem _wp13_accept\pytest-*.log | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName -Tail 1
```

预期：**1020 passed / 0 failed / 0 skipped**，exit 0。

## 5. 判据（缺一不可）

| 项 | 通过标准 |
|---|---|
| 真引擎 | `engine=dsh`、`mock=false`、`profile=biz` |
| e2e | 6/6 断言、7 会话、`result=pass` |
| GPU 互动 | `nvidia-smi` 采样出现 >0%（理想 100%）；prompt/generation/request 三个增量都 >0 |
| 工作台 | B3 26/26、`ok=true`、join 100%、final 可查 |
| 审计 | review 链 / control 链都能 `verify_chain`（B3 已断言） |
| 禁止项 | 不用 `fixture`/`mock` 做验收；不用 `--engine real`（除非只做对照且显式 `--dev-real`）；不用 `danger-full-access` |
| 边界 | 这轮不证明真实政务质量；S1 引用/S2 材料错配等旧问题仍按契约披露 |

## 6. 常见问题

| 现象 | 处理 |
|---|---|
| 6017 health 非 200 | 跑 `_envsetup-20261202-g1\start_tunnel_6017.cmd`；实例应为 39924 |
| DSH profile 缺失 | `cd $H; $env:PYTHONPATH="src"; python dsh\setup_home.py`，再 `--check` |
| e2e `MALFORMED_RESPONSE` | 看 `runs\e2e\...\dsh\<label>\stderr.log`；不要加回步骤脚本，先看 skill/任务书 |
| B3 任务刚建就 `pending_review` | DSH 按契约自行提交了；用 `assemble=false` 留 `draft`，或直接走审批 |
| 3082 被占 | 换 3083，同时改 `http_accept.py --base` |
| 指标增量为 0 | 先确认 `mock=false`、模型名 `moe-a3b`、6017 是新实例 39924；否则测试无效 |
| 不想污染历史 | 每次用新的 `run-id` 与新的 `GOV_SCENARIO_RUN_ROOT`；不要覆盖旧 runs |

## 7. 本次已跑结果（2026-12-02，当前环境）

| 项 | 结果 |
|---|---|
| e2e `accept-01` | **6/6、175.5 s、7 会话、273 事件 / 56 工具**；`engine=dsh`、`mock=false` |
| GPU | 采样 0% → **100%**（08:15:58、08:16:36）；显存 45,004 / 49,152 MiB |
| 指标增量 | prompt **+792,309**、generation **+7,358**、request_success **+63** |
| B3 HTTP | **26/26**、3 会话、r1–r5、`final=r5`、join 100%；22.22 / 33.17 / 21.41 s |
| 证据 | `harness-v1\_wp13_accept\`、`harness-v1\runs\e2e\accept-20261202\accept-01\` |

> 日志已记录到 `experiment-log.md` **E213**（2026-12-02 新环境验收）。
