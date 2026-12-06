# run-drill3-tunnel-recovery.ps1 —— 演练 C：隧道断链 → 恢复（本地替身，标注为"模拟演练"）
#
# 复现口径（单条命令）：
#   powershell -NoProfile -ExecutionPolicy Bypass -File gates\G8-evidence\scripts\run-drill3-tunnel-recovery.ps1
#
# 本演练验证什么：网关侧端口(18081) → 服务端口(18080) 这条转发链被杀掉后，
#                 看护件（等价 Restart=always + RestartSec=5）能否拉回、要多久。
# 本演练**不验证**什么：SSH 反连、密钥/known_hosts、ServerAlive 半开检测（45s 级）、
#                 网关侧端口冲突 —— 这些必须有内网运维网关才能做，见 G8-演练记录.md §7。
#
# 度量：t0 = Stop-Process -Force 返回；t1 = 18081 首次重新返回 200 且 pid 变化。

param(
    [int]$Rounds = 2,
    [int]$RestartSec = 5
)

$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\drill-env.ps1"

$Dir       = Join-Path $Script:G8Evidence 'drill3'
$Timeline  = Join-Path $Dir 'drill3-timeline.log'
$TunnelPid = Join-Path $Dir 'tunnel.pid'
$SupPid    = Join-Path $Dir 'supervisor.pid'
$ApiPid    = Join-Path $Dir 'api.pid'
$SupLog    = Join-Path $Dir 'tunnel-supervisor.log'

$ListenPort = 18081
$Upstream   = 18080
$TunnelBase = "http://127.0.0.1:$ListenPort"

function Log-T {
    param([string]$Event, [string]$Detail = '')
    $line = '{0} {1} {2}' -f (Get-IsoNow), $Event, $Detail
    Add-Content -Path $Timeline -Value $line -Encoding UTF8
    Write-Host $line
}

New-Item -ItemType Directory -Force -Path $Dir | Out-Null

foreach ($p in @($Script:GovApiPort, $ListenPort)) {
    if (Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue) {
        throw "端口 $p 已被占用，拒绝演练（先确认是不是别人在跑）。"
    }
}

Get-ChildItem $Dir -File -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
Set-Content -Path $Timeline -Value '' -Encoding UTF8

Log-T 'DRILL-C-BEGIN' "rounds=$Rounds listen=$ListenPort upstream=$Upstream restartSec=$RestartSec host=$env:COMPUTERNAME"
Log-T 'NOTE' '【模拟演练】本地 TCP 转发替身代替 ssh -R 隧道；真隧道待内网网关就绪后补做'
Log-T 'NOTE' '本项不触碰远端 Pacer/6017 引擎，也不触碰 start_moe.sh'

# ---- 1. 起 API（不经 watchdog：本演练只观测"隧道"这一个变量） --------------
Initialize-DrillEnv
$apiOut = Join-Path $Dir 'api.out.log'
$apiErr = Join-Path $Dir 'api.err.log'
$api = Start-Process -FilePath 'python' `
    -ArgumentList @((Join-Path $Script:HarnessDir 'deploy\serve_api.py'), '--host', '127.0.0.1',
                    '--port', "$Upstream", '--log-level', 'info') `
    -WorkingDirectory $Script:HarnessDir `
    -RedirectStandardOutput $apiOut -RedirectStandardError $apiErr `
    -WindowStyle Hidden -PassThru
Set-Content -Path $ApiPid -Value $api.Id -Encoding ASCII
Log-T 'API-START' "pid=$($api.Id) port=$Upstream"
if (-not (Wait-Healthy -Seconds 90 -PollMs 250)) { throw 'api 未就绪，演练中止' }
Log-T 'API-READY' 'healthz(18080)=200'

# ---- 2. 起隧道看护 -------------------------------------------------------
$sup = Start-Process -FilePath 'powershell.exe' `
    -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $PSScriptRoot 'tunnel-supervisor.ps1'),
                    '-UpstreamPort', "$Upstream", '-ListenPort', "$ListenPort", '-RestartSec', "$RestartSec",
                    '-WorkDir', $Dir) `
    -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru
Set-Content -Path $SupPid -Value $sup.Id -Encoding ASCII
Log-T 'SUPERVISOR-START' "pid=$($sup.Id)"

$tun0 = Get-EpochMs
$tunOk = $false
while (((Get-EpochMs) - $tun0) -lt 30000) {
    if ((Get-HealthCode -Url "$TunnelBase/v1/healthz" -TimeoutSec 2) -eq '200') { $tunOk = $true; break }
    Start-Sleep -Milliseconds 250
}
if (-not $tunOk) { throw '隧道侧 30s 内未通，演练中止（失败也要留记录）' }
$fwdPid = (Get-Content $TunnelPid | Select-Object -First 1).Trim()
Log-T 'TUNNEL-READY' "pid=$fwdPid healthz(18081)=200 via_tunnel=1 tunnel_setup_ms=$((Get-EpochMs) - $tun0)"

# ---- 3. 逐轮杀死转发件 → 观测断链 → 观测恢复 -----------------------------
$results = @()
for ($round = 1; $round -le $Rounds; $round++) {
    $old = (Get-Content $TunnelPid -ErrorAction Stop | Select-Object -First 1).Trim()
    $code0 = Get-HealthCode -Url "$TunnelBase/v1/healthz" -TimeoutSec 2
    Log-T "ROUND$round-BEFORE" "tunnel_pid=$old healthz(18081)=$code0"

    $t0 = Get-EpochMs
    Stop-Process -Id ([int]$old) -Force -ErrorAction Stop       # == kill -9 转发进程
    Log-T "ROUND$round-KILL" "kill-9(Stop-Process -Force) tunnel_pid=$old t0_ms=$t0"

    # 断链取证：隧道侧必须非 200（链断），同时服务直连必须仍是 200（服务没挂）
    Start-Sleep -Milliseconds 300
    $obs0 = Get-EpochMs
    $codeK = Get-HealthCode -Url "$TunnelBase/v1/healthz" -TimeoutSec 2
    $apiCode = Get-HealthCode -Url "$($Script:GovApiBase)/v1/healthz" -TimeoutSec 2
    $overheadMs = (Get-EpochMs) - $obs0 + 300
    Log-T "ROUND$round-OBS" "healthz(隧道)=$codeK （期望非200=链断）; healthz(服务直连)=$apiCode （期望200=服务没挂）probe_ms=$overheadMs"

    $recMs = $null
    $newPid = ''
    $deadline = (Get-Date).AddSeconds(80)
    while ((Get-Date) -lt $deadline) {
        $newPid = ''
        if (Test-Path $TunnelPid) { $newPid = (Get-Content $TunnelPid | Select-Object -First 1).Trim() }
        $code = Get-HealthCode -Url "$TunnelBase/v1/healthz" -TimeoutSec 1
        if ($code -eq '200' -and $newPid -ne '' -and $newPid -ne $old) {
            $t1 = Get-EpochMs
            $recMs = $t1 - $t0
            $netMs = $recMs - $overheadMs
            Log-T "ROUND$round-RECOVERED" "new_tunnel_pid=$newPid healthz(18081)=200 RECOVERY_MS=$recMs (含取证开销 ${overheadMs}ms，净恢复约 ${netMs}ms)"
            break
        }
        Start-Sleep -Milliseconds 200
    }
    if ($null -eq $recMs) { Log-T "ROUND$round-NOT-RECOVERED" '80s 内未恢复 —— 记失败项' }
    $results += [pscustomobject]@{
        Round      = $round
        OldPid     = $old
        NewPid     = $newPid
        RecoveryMs = $recMs
        ProbeMs    = $overheadMs
        NetMs      = if ($null -ne $recMs) { $recMs - $overheadMs } else { $null }
    }
    Start-Sleep -Seconds 3
}

$ok = @($results | Where-Object { $null -ne $_.RecoveryMs -and $_.RecoveryMs -le 60000 }).Count
$maxNet = ($results | Where-Object { $null -ne $_.NetMs } | Measure-Object -Property NetMs -Maximum).Maximum
Log-T 'SUMMARY' "rounds=$Rounds recovered_within_60s=$ok / $Rounds max_recovery_ms=$(($results | Measure-Object -Property RecoveryMs -Maximum).Maximum) max_net_ms=$maxNet"

if (Test-Path $SupLog) {
    Add-Content -Path $Timeline -Value '' -Encoding UTF8
    Add-Content -Path $Timeline -Value '=== tunnel-supervisor.log（全程）===' -Encoding UTF8
    Get-Content $SupLog | Add-Content -Path $Timeline -Encoding UTF8
}

# ---- 4. 全停（按 pid，禁用按名批量杀） -----------------------------------
Stop-Process -Id $sup.Id -Force -ErrorAction SilentlyContinue
Log-T 'SUPERVISOR-STOP' "pid=$($sup.Id)"
if (Test-Path $TunnelPid) {
    $t = (Get-Content $TunnelPid | Select-Object -First 1).Trim()
    if ($t) { Stop-Process -Id ([int]$t) -Force -ErrorAction SilentlyContinue }
}
Stop-Process -Id $api.Id -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 800
$leftT = Get-NetTCPConnection -LocalPort $ListenPort -State Listen -ErrorAction SilentlyContinue
$leftA = Get-NetTCPConnection -LocalPort $Script:GovApiPort -State Listen -ErrorAction SilentlyContinue
Log-T 'TEARDOWN' "port_$ListenPort=$(if ($leftT) { 'STILL-BUSY' } else { 'free' }) port_$($Script:GovApiPort)=$(if ($leftA) { 'STILL-BUSY' } else { 'free' })"
Log-T 'DRILL-C-END' ''

Write-Host ''
Write-Host '=== RESULT ==='
$results | Format-Table -AutoSize | Out-String | Write-Host
Write-Host "recovered_within_60s=$ok/$Rounds  timeline=$Timeline"
