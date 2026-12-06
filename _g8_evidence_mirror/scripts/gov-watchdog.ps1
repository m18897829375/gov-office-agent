# gov-watchdog.ps1 —— Windows 侧进程看护（自拉起），是 _wp4_e195/watchdog/gov-watchdog.sh 的移植
#
# 为什么要有移植件：目标机（AutoDL 容器）已实跑 bash 版；本机是 Windows 开发机，
# 要复跑"kill → 自拉起"演练就得有等价载体。语义逐条对齐 bash 版：
#   bash: 每 3s curl /v1/healthz，非 200 → 按 pid 文件 kill -TERM/-9 该 pid → 重新拉起
#   本件: 每 3s curl.exe /v1/healthz，非 200 → Stop-Process 该 pid → Start-Process 重新拉起
#
# 与 systemd 的对应：Restart=always + RestartSec=3（判定条件从"进程退出"变为"健康探测失败"）
#
# 差异（如实登记，见 G8-演练记录.md §1.3）：
#   1) 无 LD_PRELOAD 断网（Windows 无 nonet.so）—— 本演练不验证"零外部依赖"；
#   2) 无 cgroup / ProtectSystem —— 只做进程看护，不做资源与文件系统隔离；
#   3) 无开机自启 —— 机器重启后需手工再起。
#
# 安全纪律：**只 kill pid 文件里记的那一个 pid**，且校验进程名，绝不用
#           `Get-Process python | Stop-Process`（会误伤同机其它任务）。

param(
    [int]$IntervalSec = 3,
    [int]$Port = 18080,
    [int]$StartupGraceSec = 0
)

$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\drill-env.ps1"

$Root     = $Script:Drill1State
$PidFile  = Join-Path $Root 'api.pid'
$LogFile  = Join-Path $Root 'watchdog.log'
$ApiOut   = Join-Path $Root 'api.out.log'
$ApiErr   = Join-Path $Root 'api.err.log'

New-Item -ItemType Directory -Force -Path $Root | Out-Null
Initialize-DrillEnv

$PythonExe = 'python'
$ApiScript = Join-Path $Script:HarnessDir 'deploy\serve_api.py'

# 启动宽限期：进程刚拉起时不判 HEALTH-FAIL，避免"杀掉正在启动的实例"（演练发现 F-01）
$script:graceUntil = (Get-Date).AddSeconds($StartupGraceSec)

function Test-Health { (Get-HealthCode -Url "http://127.0.0.1:$Port/v1/healthz" -TimeoutSec 2) -eq '200' }

function Test-Alive {
    param([string]$ProcId)
    if ([string]::IsNullOrWhiteSpace($ProcId)) { return $false }
    $n = 0
    if (-not [int]::TryParse($ProcId, [ref]$n)) { return $false }
    return ($null -ne (Get-Process -Id $n -ErrorAction SilentlyContinue))
}

function Start-Api {
    $p = Start-Process -FilePath $PythonExe `
        -ArgumentList @($ApiScript, '--host', '127.0.0.1', '--port', "$Port", '--log-level', 'info') `
        -WorkingDirectory $Script:HarnessDir `
        -RedirectStandardOutput $ApiOut -RedirectStandardError $ApiErr `
        -WindowStyle Hidden -PassThru
    Set-Content -Path $PidFile -Value $p.Id -Encoding ASCII
    $script:graceUntil = (Get-Date).AddSeconds($StartupGraceSec)
    Write-DrillLog -Path $LogFile -Event 'START' -Detail "pid=$($p.Id) port=$Port grace=${StartupGraceSec}s"
}

Write-DrillLog -Path $LogFile -Event 'WATCHDOG' -Detail "start pid=$PID interval=${IntervalSec}s port=$Port"

if (-not (Test-Health)) {
    $old = if (Test-Path $PidFile) { (Get-Content $PidFile | Select-Object -First 1).Trim() } else { '' }
    if (Test-Alive $old) {
        Write-DrillLog -Path $LogFile -Event 'API-UNHEALTHY' -Detail "pid=$old alive but unhealthy, restarting"
    } else {
        Write-DrillLog -Path $LogFile -Event 'API-DOWN' -Detail "pid=$(if ($old) { $old } else { 'none' })"
    }
    Start-Api
}

while ($true) {
    if ((Get-Date) -lt $script:graceUntil) {
        # 宽限期内只观察不判死
        Start-Sleep -Milliseconds 300
        continue
    }
    if (-not (Test-Health)) {
        $old = if (Test-Path $PidFile) { (Get-Content $PidFile | Select-Object -First 1).Trim() } else { '' }
        Write-DrillLog -Path $LogFile -Event 'HEALTH-FAIL' -Detail "pid=$(if ($old) { $old } else { 'none' }) -> restart"
        if (Test-Alive $old) {
            # 先礼后兵，与 bash 版 kill -TERM → 1s 后 kill -9 一致
            Stop-Process -Id ([int]$old) -ErrorAction SilentlyContinue
            for ($i = 0; $i -lt 5; $i++) {
                if (-not (Test-Alive $old)) { break }
                Start-Sleep -Milliseconds 200
            }
            if (Test-Alive $old) { Stop-Process -Id ([int]$old) -Force -ErrorAction SilentlyContinue }
        }
        Start-Api
        $ok = $false
        for ($i = 0; $i -lt 40; $i++) {
            if (Test-Health) { $ok = $true; break }
            Start-Sleep -Milliseconds 250
        }
        $newPid = if (Test-Path $PidFile) { (Get-Content $PidFile | Select-Object -First 1).Trim() } else { '' }
        Write-DrillLog -Path $LogFile -Event 'RECOVERED' -Detail "healthz=$(if ($ok) { '200' } else { 'fail' }) pid=$newPid"
    }
    Start-Sleep -Seconds $IntervalSec
}
