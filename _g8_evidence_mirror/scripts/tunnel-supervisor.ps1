# tunnel-supervisor.ps1 —— 隧道看护（等价 gov-tunnel.service 的 Restart=always + RestartSec=5）
#
# 语义对齐 _wp4_e195/systemd/gov-tunnel.service：
#   Restart=always   → 转发进程退出就重拉
#   RestartSec=5     → 重拉前等 5s（不抖）
#   停服语义         → 只按 pid 文件停，禁止按命令名批量杀
#
# **未覆盖**：ServerAliveInterval=15 / ServerAliveCountMax=3 对应的"半开连接"检测。
#   本替身是本地 TCP 转发，不存在 NAT 超时/链路半开；真隧道必须在有网关的内网验证。
#
# 用法：powershell -NoProfile -File tunnel-supervisor.ps1 -UpstreamPort 18080 -ListenPort 18081

param(
    [int]$UpstreamPort = 18080,
    [int]$ListenPort = 18081,
    [int]$RestartSec = 5,
    [string]$WorkDir = ''
)

$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\drill-env.ps1"

if ([string]::IsNullOrWhiteSpace($WorkDir)) { $WorkDir = Join-Path $Script:G8Evidence 'drill3' }
New-Item -ItemType Directory -Force -Path $WorkDir | Out-Null

$PidFile = Join-Path $WorkDir 'tunnel.pid'
$LogFile = Join-Path $WorkDir 'tunnel-supervisor.log'
$FwdOut = Join-Path $WorkDir 'tunnel-forwarder.out.log'
$FwdErr = Join-Path $WorkDir 'tunnel-forwarder.err.log'
$FwdPy = Join-Path $PSScriptRoot 'tunnel-forwarder.py'

function Log-Sup {
    param([string]$Event, [string]$Detail = '')
    $line = '{0} {1} {2}' -f (Get-IsoNow), $Event, $Detail
    Add-Content -Path $LogFile -Value $line -Encoding UTF8
    Write-Host $line
}

function Test-FwdAlive {
    if (-not (Test-Path $PidFile)) { return $false }
    $raw = (Get-Content $PidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
    $n = 0
    if (-not [int]::TryParse("$raw".Trim(), [ref]$n)) { return $false }
    return ($null -ne (Get-Process -Id $n -ErrorAction SilentlyContinue))
}

function Start-Fwd {
    $p = Start-Process -FilePath 'python' `
        -ArgumentList @($FwdPy, '--listen-port', "$ListenPort", '--upstream-port', "$UpstreamPort") `
        -WorkingDirectory $PSScriptRoot `
        -RedirectStandardOutput $FwdOut -RedirectStandardError $FwdErr `
        -WindowStyle Hidden -PassThru
    Set-Content -Path $PidFile -Value $p.Id -Encoding ASCII
    Log-Sup 'TUNNEL-START' "pid=$($p.Id) listen=127.0.0.1:$ListenPort upstream=127.0.0.1:$UpstreamPort restartSec=$RestartSec"
}

Log-Sup 'SUPERVISOR' "start pid=$PID listen=$ListenPort upstream=$UpstreamPort"
if (-not (Test-FwdAlive)) {
    Log-Sup 'TUNNEL-DOWN' 'pid file missing or process gone -> initial start'
    Start-Fwd
}

while ($true) {
    if (-not (Test-FwdAlive)) {
        Log-Sup 'TUNNEL-EXIT' 'forwarder process gone -> restart'
        Start-Sleep -Seconds $RestartSec          # RestartSec=5
        Start-Fwd
    }
    Start-Sleep -Milliseconds 300
}
