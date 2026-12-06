# run-drill1-crash-selfrestart.ps1 —— 演练 A：gov-api 崩溃 → 自拉起（3 轮 kill -9 等价操作）
#
# 复现口径（单条命令即可重跑）：
#   powershell -NoProfile -ExecutionPolicy Bypass -File gates\G8-evidence\scripts\run-drill1-crash-selfrestart.ps1
#
# 度量：
#   t0 = Stop-Process -Force 返回的瞬间（等价 bash `kill -9`）
#   t1 = 首次观测到 healthz=200 且 pid 文件里的 pid 已变化（轮询 200ms）
#   RECOVERY_MS = t1 - t0（含"断链取证"那一次 curl 的开销，故为上界）
#   NetMs       = RECOVERY_MS - 取证开销（扣掉 sleep 200ms + 一次探测耗时）
#
# 安全边界（硬约束，来自派单）：
#   * 只在**本地** 127.0.0.1:18080 上演练，不碰远端、不碰 start_moe.sh、不碰 6017 引擎；
#   * 只用 pid 文件定位进程，禁止按进程名批量杀；
#   * 演练结束把起的 watchdog 与 api 全部按 pid 停掉，不留后台进程。

param(
    [int]$Rounds = 3,
    [int]$WatchIntervalSec = 3,
    [int]$StartupGraceSec = 0,
    [string]$Tag = 'main'
)

$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\drill-env.ps1"

$Timeline  = Join-Path $Script:Drill1Dir ("drill1-timeline{0}.log" -f $(if ($Tag) { ".$Tag" } else { '' }))
$WdPidFile = Join-Path $Script:Drill1State 'watchdog.pid'
$ApiPidFile = Join-Path $Script:Drill1State 'api.pid'

function Wait-ApiStable {
    # 等待"api.pid 指向的进程还活着 + healthz=200"连续两次成立（间隔 ≥1s）。
    # 存在的理由：watchdog 的冷启动竞态（演练发现 F-01）会让 api.pid 在头几秒内指向
    # 一个已死的 pid；不稳住基线就杀，会把"竞态"误记成"恢复失败"。
    param([int]$Seconds = 90)
    $deadline = (Get-Date).AddSeconds($Seconds)
    $stable = 0
    $lastPid = ''
    while ((Get-Date) -lt $deadline) {
        $cur = if (Test-Path $ApiPidFile) { (Get-Content $ApiPidFile | Select-Object -First 1).Trim() } else { '' }
        $alive = $false
        if ($cur -match '^\d+$') { $alive = $null -ne (Get-Process -Id ([int]$cur) -ErrorAction SilentlyContinue) }
        if ($alive -and (Get-HealthCode -TimeoutSec 1) -eq '200' -and $cur -eq $lastPid) {
            $stable++
            if ($stable -ge 2) { return $cur }
        } else {
            $stable = 0
        }
        $lastPid = $cur
        Start-Sleep -Seconds 1
    }
    throw 'Wait-ApiStable 超时：api 90s 内未稳定'
}

function Log-T {
    param([string]$Event, [string]$Detail = '')
    $line = '{0} {1} {2}' -f (Get-IsoNow), $Event, $Detail
    Add-Content -Path $Timeline -Value $line -Encoding UTF8
    Write-Host $line
}

# ---- 0. 前置检查 -----------------------------------------------------------
New-Item -ItemType Directory -Force -Path $Script:Drill1Dir | Out-Null

$busy = Get-NetTCPConnection -LocalPort $Script:GovApiPort -State Listen -ErrorAction SilentlyContinue
if ($busy) {
    $owner = ($busy | Select-Object -First 1).OwningProcess
    throw "端口 $($Script:GovApiPort) 已被 pid=$owner 占用，拒绝在别人的进程上演练。先确认后释放。"
}

if (Test-Path $Script:Drill1State) { Remove-Item -Recurse -Force $Script:Drill1State }
New-Item -ItemType Directory -Force -Path $Script:Drill1State | Out-Null
Set-Content -Path $Timeline -Value '' -Encoding UTF8

Log-T 'DRILL-A-BEGIN' "rounds=$Rounds interval=${WatchIntervalSec}s grace=${StartupGraceSec}s port=$($Script:GovApiPort) host=$env:COMPUTERNAME"
Log-T 'ENV' "profile=$($Script:DrillProfile) allowlist=$($Script:DrillAllowlist) state=$($Script:Drill1State)"
Log-T 'NOTE' '本机端口 18080 与 _wp4_e195 目标机一致；生产端口为 8080'

# ---- 1. 起 watchdog --------------------------------------------------------
$wdArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $PSScriptRoot 'gov-watchdog.ps1'),
            '-IntervalSec', "$WatchIntervalSec", '-Port', "$($Script:GovApiPort)",
            '-StartupGraceSec', "$StartupGraceSec")
$wd = Start-Process -FilePath 'powershell.exe' -ArgumentList $wdArgs `
    -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru
Set-Content -Path $WdPidFile -Value $wd.Id -Encoding ASCII
Log-T 'WATCHDOG-START' "pid=$($wd.Id) cmd=gov-watchdog.ps1 -IntervalSec $WatchIntervalSec -StartupGraceSec $StartupGraceSec"

# 冷启动计时（不作为验收项，只做记录：Windows 上 uvicorn 起得比 Linux 慢）
$cold0 = Get-EpochMs
if (-not (Wait-Healthy -Seconds 90 -PollMs 250)) {
    Log-T 'COLD-START-FAIL' 'healthz 未在 90s 内 200，演练中止（失败也要留记录）'
    throw 'drill A aborted: api never became healthy'
}
$coldMs = (Get-EpochMs) - $cold0
$coldPid0 = if (Test-Path $ApiPidFile) { (Get-Content $ApiPidFile | Select-Object -First 1).Trim() } else { '' }
$coldPid = Wait-ApiStable -Seconds 90
if ($coldPid -ne $coldPid0) {
    Log-T 'COLD-START-RACE' "首次探活时 api.pid=$coldPid0 但该进程已被 watchdog 重启；稳定 pid=$coldPid（演练发现 F-01 的直接证据）"
}
Log-T 'COLD-START-OK' "pid=$coldPid healthz=200 cold_start_ms=$coldMs (稳定口径)"

# ---- 2. 逐轮 kill -9 → 等待自拉起 ----------------------------------------
$results = @()
for ($round = 1; $round -le $Rounds; $round++) {
    # 每轮开始前把基线稳住：pid 活着 + healthz 200（连续两次采样一致）
    $stable = Wait-ApiStable -Seconds 60
    $old = (Get-Content $ApiPidFile -ErrorAction Stop | Select-Object -First 1).Trim()
    if ($stable -ne $old) { Log-T "ROUND$round-BASELINE" "Wait-ApiStable 返回 $stable 与 pid 文件 $old 不一致，以 pid 文件为准" }
    $code0 = Get-HealthCode -TimeoutSec 2
    $alive0 = $null -ne (Get-Process -Id ([int]$old) -ErrorAction SilentlyContinue)

    Log-T "ROUND$round-BEFORE" "pid=$old healthz=$code0 alive=$(if ($alive0) { 'yes' } else { 'no' })"
    if (-not $alive0) { throw "ROUND${round}: pid=$old 不存在，基线不稳，拒绝继续" }

    $t0 = Get-EpochMs
    Stop-Process -Id ([int]$old) -Force -ErrorAction Stop         # == kill -9
    Log-T "ROUND$round-KILL" "kill-9(Stop-Process -Force) pid=$old t0_ms=$t0"

    # 断链取证：必须看到 000（连接被拒）才证明"真的断了"，不是"没测到"
    # 注意 probe 本身在 Windows 上要约 1s（连不上要等），这笔开销计入 overhead
    Start-Sleep -Milliseconds 200
    $obs0 = Get-EpochMs
    $codeK = Get-HealthCode -TimeoutSec 1
    $probeMs = (Get-EpochMs) - $obs0
    $overheadMs = 200 + $probeMs
    Log-T "ROUND$round-OBS" "healthz=$codeK (期望 000，证明真的断了) probe_ms=$probeMs elapsed_from_t0_ms=$((Get-EpochMs) - $t0)"

    $recMs = $null
    $newPid = ''
    $deadline = (Get-Date).AddSeconds(80)
    while ((Get-Date) -lt $deadline) {
        $newPid = ''
        if (Test-Path $ApiPidFile) { $newPid = (Get-Content $ApiPidFile | Select-Object -First 1).Trim() }
        $code = Get-HealthCode -TimeoutSec 1
        if ($code -eq '200' -and $newPid -ne '' -and $newPid -ne $old) {
            $t1 = Get-EpochMs
            $recMs = $t1 - $t0
            $netMs = $recMs - $overheadMs
            Log-T "ROUND$round-RECOVERED" "new_pid=$newPid healthz=200 t1_ms=$t1 RECOVERY_MS=$recMs (含断链取证开销 ${overheadMs}ms，净恢复约 ${netMs}ms)"
            break
        }
        Start-Sleep -Milliseconds 200
    }
    if ($null -eq $recMs) {
        Log-T "ROUND$round-NOT-RECOVERED" '80s 内未恢复 —— 记失败项'
    }
    $results += [pscustomobject]@{
        Round      = $round
        OldPid     = $old
        NewPid     = $newPid
        RecoveryMs = $recMs
        ProbeMs    = $overheadMs
        NetMs      = if ($null -ne $recMs) { $recMs - $overheadMs } else { $null }
    }
    # 留出窗口，让 watchdog 走完一轮 sleep，再做下一轮（对齐 bash 版 sleep 12）
    Start-Sleep -Seconds 12
}

# ---- 3. 汇总 + 全程 watchdog.log ------------------------------------------
$ok = @($results | Where-Object { $null -ne $_.RecoveryMs -and $_.RecoveryMs -le 30000 }).Count
$maxNet = ($results | Where-Object { $null -ne $_.NetMs } | Measure-Object -Property NetMs -Maximum).Maximum
Log-T 'SUMMARY' "rounds=$Rounds recovered_within_30s=$ok / $Rounds max_recovery_ms=$(($results | Measure-Object -Property RecoveryMs -Maximum).Maximum) max_net_ms=$maxNet"

$wdLog = Join-Path $Script:Drill1State 'watchdog.log'
if (Test-Path $wdLog) {
    Add-Content -Path $Timeline -Value '' -Encoding UTF8
    Add-Content -Path $Timeline -Value '=== watchdog.log（全程）===' -Encoding UTF8
    Get-Content $wdLog | Add-Content -Path $Timeline -Encoding UTF8
}
Add-Content -Path $Timeline -Value '' -Encoding UTF8
Add-Content -Path $Timeline -Value '=== 进程快照 ===' -Encoding UTF8
Get-Process -Id ([int]$wd.Id) -ErrorAction SilentlyContinue |
    Select-Object Id, ProcessName, StartTime | Format-Table -AutoSize | Out-String |
    Add-Content -Path $Timeline -Encoding UTF8

# ---- 4. 按 pid 停服（不留后台进程） --------------------------------------
Stop-Process -Id $wd.Id -Force -ErrorAction SilentlyContinue
Log-T 'WATCHDOG-STOP' "pid=$($wd.Id)"
Stop-PidFileProcess -PidFile $ApiPidFile | Out-Null
$apiNow = if (Test-Path $ApiPidFile) { (Get-Content $ApiPidFile | Select-Object -First 1).Trim() } else { '' }
if ($apiNow) { Stop-Process -Id ([int]$apiNow) -Force -ErrorAction SilentlyContinue }
Start-Sleep -Milliseconds 500
$left = Get-NetTCPConnection -LocalPort $Script:GovApiPort -State Listen -ErrorAction SilentlyContinue
Log-T 'TEARDOWN' "port_listening=$(if ($left) { 'STILL-BUSY' } else { 'free' }) watchdogs_left=$(if ($null -ne (Get-Process -Id $wd.Id -ErrorAction SilentlyContinue)) { 'yes' } else { 'no' })"
Log-T 'DRILL-A-END' ''

Write-Host ''
Write-Host '=== RESULT ==='
$results | Format-Table -AutoSize | Out-String | Write-Host
Write-Host "recovered_within_30s=$ok/$Rounds  timeline=$Timeline"
