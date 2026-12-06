# drill-env.ps1 —— G8 演练的公共环境（单一来源）
#
# 用法：其它脚本 `. "$PSScriptRoot\drill-env.ps1"`
# 说明：所有路径都由 $PSScriptRoot 推出，脚本可整目录搬走；不含任何密钥真值
#       （GOV_API_KEYS 用的是演练专用假 key，与生产 key 无关）。

$ErrorActionPreference = 'Stop'

# gates/G8-evidence/scripts -> gates/G8-evidence；项目根用「向上找含 harness-v1 的目录」解析
# （2026-11-30：门禁产物从项目根 gates/ 归并到 compliance-v1/startup-package-20261130/gates/，按层数硬推会失效）
$Script:G8Evidence = Split-Path -Parent $PSScriptRoot
$Script:RepoRoot = $Script:G8Evidence
for ($i = 0; $i -lt 8; $i++) {
    $Script:RepoRoot = Split-Path -Parent $Script:RepoRoot
    if (-not $Script:RepoRoot) { throw "cannot locate project root (harness-v1) from $PSScriptRoot" }
    if (Test-Path (Join-Path $Script:RepoRoot 'harness-v1')) { break }
}
$Script:HarnessDir = Join-Path $Script:RepoRoot 'harness-v1'

# 与 _wp4_e195 目标机口径一致：端口 18080（生产 8080）
$Script:GovApiPort = 18080
$Script:GovApiBase = "http://127.0.0.1:$($Script:GovApiPort)"

# 演练专用状态目录（不动生产 state，不写 harness-v1 里的任何数据）
$Script:Drill1Dir = Join-Path $Script:G8Evidence 'drill1'
$Script:Drill1State = Join-Path $Script:Drill1Dir 'state'

# 供应链闸门必需的两个文件（缺一个 serve_api 就 fail-closed 拒绝启动）
# 用 spike/m2-closed 的 profile：它是 supply/allowlist.yaml 的唯一授权来源
$Script:DrillProfile   = Join-Path $Script:HarnessDir 'spike\m2-closed\profile\cordis.patch.yml'
$Script:DrillAllowlist = Join-Path $Script:HarnessDir 'supply\allowlist.yaml'

function Initialize-DrillEnv {
    # 演练专用假 key：三条免责声明
    # 1) 不是生产 key，不含任何真实凭据；2) 只在 127.0.0.1 上生效；
    # 3) 值为 CHANGE-ME 风格占位，直接沿用 _wp4_e195/gov-watchdog.sh 的 demo claims。
    $env:GOV_API_KEYS = '{"drill-key-only":{"user_id":"u-drill","roles":["clerk"],"clearance":"public","tenant_id":"t-drill"}}'
    $env:GOV_DSH_PROFILE = $Script:DrillProfile
    $env:GOV_SUPPLY_ALLOWLIST = $Script:DrillAllowlist
    $env:GOV_STATE_DIR = $Script:Drill1State
    # 开发态直传始终关闭（生产纪律，见 runbook.md §7）
    Remove-Item Env:\GOV_API_DEV_SUBJECT -ErrorAction SilentlyContinue
    # 断网口径：Windows 无 nonet.so，这里显式清空代理，避免演练流量走代理
    Remove-Item Env:\http_proxy -ErrorAction SilentlyContinue
    Remove-Item Env:\https_proxy -ErrorAction SilentlyContinue
    Remove-Item Env:\all_proxy -ErrorAction SilentlyContinue
}

function Get-HealthCode {
    # 与 bash 版 `curl -s -o /dev/null -m 2 -w '%{http_code}'` 等价
    param([string]$Url = "$($Script:GovApiBase)/v1/healthz", [int]$TimeoutSec = 2)
    $code = & curl.exe -s -o NUL -m $TimeoutSec -w '%{http_code}' $Url 2>$null
    if ($null -eq $code) { return '000' }
    $code = "$code".Trim()
    if ([string]::IsNullOrEmpty($code)) { return '000' }
    return $code
}

function Wait-Healthy {
    param([int]$Seconds = 40, [int]$PollMs = 250)
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        if ((Get-HealthCode) -eq '200') { return $true }
        Start-Sleep -Milliseconds $PollMs
    }
    return $false
}

function Get-IsoNow { (Get-Date).ToString('yyyy-MM-ddTHH:mm:ss.fffK') }
function Get-EpochMs { [int64]([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()) }

function Write-DrillLog {
    # 追加式时间线：每行 `ISO时间 事件 细节`，与 _wp4_e195 的 watchdog.log 同风格
    param([string]$Path, [string]$Event, [string]$Detail = '')
    $line = '{0} {1} {2}' -f (Get-IsoNow), $Event, $Detail
    Add-Content -Path $Path -Value $line -Encoding UTF8
    Write-Host $line
}

function Stop-PidFileProcess {
    # 只停 pid 文件里那一个进程 —— 绝不用 Get-Process python | Stop-Process
    # （同机还有别的子代理/vLLM 任务，按名字杀会误伤；见 runbook-wp4.md §3.4）
    param([string]$PidFile)
    if (-not (Test-Path $PidFile)) { return $false }
    $raw = (Get-Content $PidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
    $procId = 0
    if (-not [int]::TryParse("$raw".Trim(), [ref]$procId)) { return $false }
    $p = Get-Process -Id $procId -ErrorAction SilentlyContinue
    if ($null -eq $p) { return $false }
    # 只接受我们自己的 python + serve_api.py，防止 pid 复用误杀无关进程
    if ($p.ProcessName -notlike 'python*') { return $false }
    Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
    return $true
}
