# Start SSH tunnel: local 6017 -> remote 6017 (AutoDL 48873, MoE vLLM 2026-11-30 instance)
# Key auth (setup key already installed on the instance); pid file kept next to this script.
param(
    [string]$SshHost = 'connect.westd.seetacloud.com',
    [int]$SshPort = 48873,
    [string]$KeyName = 'autodl_3090',
    [int]$LocalPort = 6017,
    [int]$RemotePort = 6017
)
$ErrorActionPreference = 'Stop'
$ssh = 'C:\Windows\System32\OpenSSH\ssh.exe'
$key = Join-Path $env:USERPROFILE ".ssh\$KeyName"
$pidFile = Join-Path $PSScriptRoot ".tunnel_6017_$SshPort.pid"
$logFile = Join-Path $PSScriptRoot "tunnel_6017_$SshPort.log"
$outFile = Join-Path $PSScriptRoot "tunnel_6017_$SshPort.out"

if (Test-Path $pidFile) {
    $old = (Get-Content $pidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($old) {
        $proc = Get-Process -Id ([int]$old) -ErrorAction SilentlyContinue
        if ($proc) { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue }
    }
}

$sshArgs = @(
    '-i', $key,
    '-p', "$SshPort",
    '-o', 'IdentitiesOnly=yes',
    '-o', 'StrictHostKeyChecking=no',
    '-o', 'ServerAliveInterval=30',
    '-o', 'ExitOnForwardFailure=yes',
    '-N',
    '-L', "${LocalPort}:127.0.0.1:${RemotePort}",
    "root@$SshHost"
)
$p = Start-Process -FilePath $ssh -ArgumentList $sshArgs -WindowStyle Hidden -PassThru -RedirectStandardOutput $outFile -RedirectStandardError $logFile
$p.Id | Set-Content -Path $pidFile
Start-Sleep -Seconds 3

try {
    $r = Invoke-WebRequest -Uri "http://127.0.0.1:$LocalPort/health" -TimeoutSec 8 -UseBasicParsing
    Write-Host "tunnel_pid=$($p.Id) ssh_port=$SshPort local=$LocalPort remote=$RemotePort health=$($r.StatusCode)"
} catch {
    Write-Host "tunnel_pid=$($p.Id) ssh_port=$SshPort health_error=$($_.Exception.Message)"
}
