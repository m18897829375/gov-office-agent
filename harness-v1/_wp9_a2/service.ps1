# WP9（a2）服务化看护：SSH 隧道 + Pacer（Windows 侧，对齐 _wp4_e195 的 systemd 单元）
#
# 对应关系（详见 _wp9_a2\SERVICE-RUNBOOK.md）：
#   _wp4_e195\systemd\gov-tunnel.service  <-> 本脚本的 Tunnel 子进程（Restart=always / RestartSec）
#   _wp4_e195\systemd\pacer.service       <-> 本脚本的 Pacer  子进程
#   _wp4_e195\watchdog\gov-watchdog.sh    <-> 本脚本的 `run` 看护循环（只看 pid + 探活，绝不按名杀）
#
# 纪律：
#   * **只 kill 自己 pid 文件里记的进程**（不 pkill / 不按名字杀；同机还有别人的实验在跑）。
#   * 启动顺序固定：先隧道（等本地端口 Listen）→ 再 Pacer（等 /healthz 200）。
#   * 默认端口 6017/6020（生产）；换端口验证用 -TunnelPort 6018 -PacerPort 6021，
#     两套实例的状态目录按端口分桶，互不影响。
#
# 用法：
#   powershell -NoProfile -File _wp9_a2\service.ps1 -Action status
#   powershell -NoProfile -File _wp9_a2\service.ps1 -Action start
#   powershell -NoProfile -File _wp9_a2\service.ps1 -Action stop
#   powershell -NoProfile -File _wp9_a2\service.ps1 -Action run        # 前台看护循环（start 会以隐藏窗口拉起它）
param(
    [ValidateSet('start', 'stop', 'status', 'run')]
    [string]$Action = 'status',
    [int]$TunnelPort = 6017,
    [int]$PacerPort = 6020,
    [int]$RemotePort = 6017,
    [int]$SshPort = 19130,
    [string]$SshHost = 'connect.westd.seetacloud.com',
    [string]$KeyName = 'autodl_3090',
    [string]$PacerDir = 'C:\Users\ASUS\Desktop\workspace\pacer',
    [string]$Python = 'C:\Users\ASUS\AppData\Local\Programs\Python\Python311\python.exe',
    [int]$IntervalSec = 5,
    [int]$ReadyTimeoutSec = 60
)
$ErrorActionPreference = 'Stop'
$ssh = 'C:\Windows\System32\OpenSSH\ssh.exe'
$key = Join-Path $env:USERPROFILE ".ssh\$KeyName"

# 状态目录按端口分桶：6017/6020 与 6018/6021 是两套互不干扰的实例
$instance = "$TunnelPort-$PacerPort"
$state = Join-Path $PSScriptRoot "state\$instance"
New-Item -ItemType Directory -Force -Path $state | Out-Null
$tunnelPidFile = Join-Path $state 'tunnel.pid'
$pacerPidFile = Join-Path $state 'pacer.pid'
$supPidFile = Join-Path $state 'supervisor.pid'
$supLog = Join-Path $state 'supervisor.log'
$statusFile = Join-Path $state 'status.json'

function Write-Log([string]$message) {
    $line = "$(Get-Date -Format 'yyyy-MM-ddTHH:mm:ssK') [$instance] $message"
    Add-Content -Path $supLog -Value $line -Encoding utf8
    Write-Host $line
}

function Read-Pid([string]$file) {
    if (-not (Test-Path $file)) { return 0 }
    $raw = (Get-Content $file -ErrorAction SilentlyContinue | Select-Object -First 1)
    $value = 0
    if ([int]::TryParse([string]$raw, [ref]$value)) { return $value }
    return 0
}

function Test-Pid([int]$procId) {
    if ($procId -le 0) { return $false }
    return $null -ne (Get-Process -Id $procId -ErrorAction SilentlyContinue)
}

function Test-PortListening([int]$port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $task = $client.ConnectAsync('127.0.0.1', $port)
        if (-not $task.Wait(1200)) { return $false }
        return $client.Connected
    } catch {
        return $false
    } finally {
        $client.Dispose()
    }
}

function Test-PacerHealth([int]$port) {
    try {
        $r = Invoke-WebRequest "http://127.0.0.1:$port/healthz" -TimeoutSec 3 -UseBasicParsing
        return ($r.StatusCode -eq 200)
    } catch {
        return $false
    }
}

function Stop-Child([string]$file, [string]$label) {
    $procId = Read-Pid $file
    if (Test-Pid $procId) {
        Write-Log "STOP $label pid=$procId"
        Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
        for ($i = 0; $i -lt 20; $i++) {
            if (-not (Test-Pid $procId)) { break }
            Start-Sleep -Milliseconds 200
        }
    }
    Remove-Item $file -Force -ErrorAction SilentlyContinue
}

function Start-Tunnel() {
    if (-not (Test-Path $ssh)) { throw "ssh not found: $ssh" }
    if (-not (Test-Path $key)) { throw "ssh key not found: $key" }
    $sshArgs = @(
        '-i', $key,
        '-p', "$SshPort",
        '-o', 'IdentitiesOnly=yes',
        '-o', 'StrictHostKeyChecking=no',
        '-o', 'ServerAliveInterval=30',
        '-o', 'ExitOnForwardFailure=yes',
        '-N',
        '-L', "${TunnelPort}:127.0.0.1:${RemotePort}",
        "root@$SshHost"
    )
    $p = Start-Process -FilePath $ssh -ArgumentList $sshArgs -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $state 'tunnel.out') `
        -RedirectStandardError (Join-Path $state 'tunnel.log')
    $p.Id | Set-Content -Path $tunnelPidFile -Encoding utf8
    Write-Log "START tunnel pid=$($p.Id) local=$TunnelPort -> $SshHost`:$SshPort remote=127.0.0.1:$RemotePort"
    return $p.Id
}

function Start-Pacer() {
    if (-not (Test-Path $PacerDir)) { throw "pacer dir not found: $PacerDir" }
    if (-not (Test-Path $Python)) { throw "python not found: $Python" }
    # E126 生产口径（与 _envsetup-20261130\start_pacer.ps1 同值）；ENGINE_BASE 指向**本实例**的隧道口
    $env:PACER_HOST = '127.0.0.1'
    $env:PACER_PORT = "$PacerPort"
    $env:PACER_ENGINE_BASE = "http://127.0.0.1:$TunnelPort"
    $env:PACER_MAX_IN_FLIGHT = '16'
    $env:PACER_PACE_MS = '100'
    $env:PACER_AGING_SECONDS = '60'
    $env:PACER_KV_HIGH = '0.80'
    $env:PACER_KV_LOW = '0.70'
    $env:PACER_MAX_QUEUE_WAIT_SECONDS = '300'
    $env:PACER_FORWARD_STALL_SECONDS = '5'
    $env:PACER_LENGTH_ROUTING = 'true'
    $env:PACER_LOG_FILE = (Join-Path $state 'pacer-service.log')
    $p = Start-Process -FilePath $Python -ArgumentList '-m', 'pacer' -WorkingDirectory $PacerDir `
        -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $state 'pacer.out') `
        -RedirectStandardError (Join-Path $state 'pacer.err')
    $p.Id | Set-Content -Path $pacerPidFile -Encoding utf8
    Write-Log "START pacer pid=$($p.Id) port=$PacerPort engine=$env:PACER_ENGINE_BASE"
    return $p.Id
}

# 固定顺序：隧道就绪（端口 Listen）→ 才起 Pacer（healthz 200）
function Ensure-Stack() {
    $tunnelId = Read-Pid $tunnelPidFile
    if (-not (Test-Pid $tunnelId)) {
        Stop-Child $tunnelPidFile 'tunnel'
        $tunnelId = Start-Tunnel
    }
    $deadline = (Get-Date).AddSeconds($ReadyTimeoutSec)
    while ((Get-Date) -lt $deadline -and -not (Test-PortListening $TunnelPort)) { Start-Sleep -Milliseconds 500 }
    if (-not (Test-PortListening $TunnelPort)) {
        Write-Log "TUNNEL not listening on $TunnelPort (pid=$tunnelId) — pacer 不启动，等下一轮"
        return
    }
    $pacerId = Read-Pid $pacerPidFile
    if (-not (Test-Pid $pacerId) -or -not (Test-PacerHealth $PacerPort)) {
        if (Test-Pid $pacerId) { Write-Log "PACER unhealthy (pid=$pacerId) -> restart" } else { Write-Log "PACER down (pid=$pacerId)" }
        Stop-Child $pacerPidFile 'pacer'
        Start-Pacer | Out-Null
        $deadline = (Get-Date).AddSeconds($ReadyTimeoutSec)
        while ((Get-Date) -lt $deadline -and -not (Test-PacerHealth $PacerPort)) { Start-Sleep -Milliseconds 800 }
        Write-Log "PACER healthz_ok=$(Test-PacerHealth $PacerPort) pid=$(Read-Pid $pacerPidFile)"
    }
}

function Get-Status() {
    $tunnelId = Read-Pid $tunnelPidFile
    $pacerId = Read-Pid $pacerPidFile
    $supId = Read-Pid $supPidFile
    [ordered]@{
        instance          = $instance
        tunnel_port       = $TunnelPort
        pacer_port        = $PacerPort
        tunnel_pid        = $tunnelId
        tunnel_alive      = (Test-Pid $tunnelId)
        tunnel_listening  = (Test-PortListening $TunnelPort)
        pacer_pid         = $pacerId
        pacer_alive       = (Test-Pid $pacerId)
        pacer_healthz_200 = (Test-PacerHealth $PacerPort)
        supervisor_pid    = $supId
        supervisor_alive  = (Test-Pid $supId)
        state_dir         = $state
    }
}

switch ($Action) {
    'status' {
        $s = Get-Status
        $s | ConvertTo-Json -Depth 3
        break
    }
    'start' {
        if ((Test-Pid (Read-Pid $supPidFile))) {
            Write-Host "supervisor already running pid=$(Read-Pid $supPidFile) (state=$state)"
            break
        }
        # **优先脱离调用者的进程树**：从交互 shell 里 Start-Process 的话，supervisor 是该
        # shell 的子孙，shell 一关（或作业对象一清理）会把 supervisor + tunnel + pacer
        # 整条链带走。Win32_Process.Create 由 WMI 提供程序建进程，没有这个父子关系。
        # 但本机实测 WMI 这条路对含中文的路径可能直接失败（子进程秒退），所以**验证存活**，
        # 退了就回落到 Start-Process 并明确告知（回落版随启动它的窗口一起生死）。
        $argLine = @(
            'powershell.exe -NoProfile -ExecutionPolicy Bypass',
            ('-File "{0}"' -f $PSCommandPath),
            '-Action run',
            "-TunnelPort $TunnelPort", "-PacerPort $PacerPort",
            "-RemotePort $RemotePort", "-SshPort $SshPort",
            "-SshHost $SshHost", "-KeyName $KeyName",
            "-IntervalSec $IntervalSec", "-ReadyTimeoutSec $ReadyTimeoutSec"
        ) -join ' '
        $supId = 0
        $launchMode = ''
        try {
            $created = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $argLine }
            if ($created.ReturnValue -eq 0) {
                $supId = [int]$created.ProcessId
                Start-Sleep -Seconds 3
                if (Test-Pid $supId) { $launchMode = 'detached (WMI)' } else { $supId = 0 }
            }
        } catch {
            Write-Host "WMI launch failed: $($_.Exception.Message)"
        }
        if ($supId -le 0) {
            $p = Start-Process -FilePath 'powershell.exe' `
                -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $PSCommandPath,
                    '-Action', 'run', '-TunnelPort', "$TunnelPort", '-PacerPort', "$PacerPort",
                    '-RemotePort', "$RemotePort", '-SshPort', "$SshPort",
                    '-SshHost', $SshHost, '-KeyName', $KeyName,
                    '-IntervalSec', "$IntervalSec", '-ReadyTimeoutSec', "$ReadyTimeoutSec") `
                -WindowStyle Hidden -PassThru `
                -RedirectStandardOutput (Join-Path $state 'supervisor.out') `
                -RedirectStandardError (Join-Path $state 'supervisor.err')
            $supId = [int]$p.Id
            $launchMode = 'Start-Process (与启动它的窗口同生死)'
        }
        $supId | Set-Content -Path $supPidFile -Encoding utf8
        Write-Host "supervisor pid=$supId state=$state mode=$launchMode"
        break
    }
    'stop' {
        Stop-Child $pacerPidFile 'pacer'
        Stop-Child $tunnelPidFile 'tunnel'
        $supId = Read-Pid $supPidFile
        if (Test-Pid $supId) { Stop-Process -Id $supId -Force -ErrorAction SilentlyContinue }
        Remove-Item $supPidFile -Force -ErrorAction SilentlyContinue
        Write-Host "stopped instance=$instance"
        break
    }
    'run' {
        $PID | Set-Content -Path $supPidFile -Encoding utf8
        Write-Log "SUPERVISOR start pid=$PID interval=${IntervalSec}s tunnel=$TunnelPort pacer=$PacerPort"
        $tunnelWasDown = $false
        while ($true) {
            try {
                $tunnelId = Read-Pid $tunnelPidFile
                if (-not (Test-Pid $tunnelId) -or -not (Test-PortListening $TunnelPort)) {
                    if (-not $tunnelWasDown) { Write-Log "TUNNEL down (pid=$tunnelId) -> restart"; $tunnelWasDown = $true }
                    Ensure-Stack
                } else {
                    if ($tunnelWasDown) { Write-Log "TUNNEL recovered pid=$(Read-Pid $tunnelPidFile)"; $tunnelWasDown = $false }
                    $pacerId = Read-Pid $pacerPidFile
                    if (-not (Test-Pid $pacerId) -or -not (Test-PacerHealth $PacerPort)) {
                        Write-Log "PACER down/unhealthy (pid=$pacerId) -> restart"
                        Ensure-Stack
                        Write-Log "PACER recovered pid=$(Read-Pid $pacerPidFile) healthz_ok=$(Test-PacerHealth $PacerPort)"
                    }
                }
                (Get-Status) | ConvertTo-Json -Depth 3 | Set-Content -Path $statusFile -Encoding utf8
            } catch {
                Write-Log "SUPERVISOR error: $($_.Exception.Message)"
            }
            Start-Sleep -Seconds $IntervalSec
        }
    }
}
