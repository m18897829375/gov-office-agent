param([int]$Port = 6020)
$ErrorActionPreference = 'Continue'
$root = "C:\Users\ASUS\Desktop\agent开发项目\_envsetup-20261202-g1"
$runs = Join-Path $root 'runs'
New-Item -ItemType Directory -Force -Path $runs | Out-Null

# E126 production-shaped Pacer config (documented in experiment-log E126)
$env:PACER_HOST = '127.0.0.1'
$env:PACER_PORT = "$Port"
$env:PACER_ENGINE_BASE = 'http://127.0.0.1:6017'
$env:PACER_MAX_IN_FLIGHT = '16'
$env:PACER_PACE_MS = '100'
$env:PACER_AGING_SECONDS = '60'
$env:PACER_KV_HIGH = '0.80'
$env:PACER_KV_LOW = '0.70'
$env:PACER_MAX_QUEUE_WAIT_SECONDS = '300'
$env:PACER_FORWARD_STALL_SECONDS = '5'
$env:PACER_LENGTH_ROUTING = 'true'
$env:PACER_LOG_FILE = (Join-Path $runs 'pacer-service.log')

$pacerDir = 'C:\Users\ASUS\Desktop\workspace\pacer'
$python = 'C:\Users\ASUS\AppData\Local\Programs\Python\Python311\python.exe'
$outLog = Join-Path $runs 'pacer.out.log'
$errLog = Join-Path $runs 'pacer.err.log'

$p = Start-Process -FilePath $python -ArgumentList '-m','pacer' -WorkingDirectory $pacerDir `
        -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $outLog -RedirectStandardError $errLog
$p.Id | Set-Content (Join-Path $root '.pacer.pid')
Write-Host "pacer_pid=$($p.Id) port=$Port"

$ok = $false
$sw = [System.Diagnostics.Stopwatch]::StartNew()
while ($sw.Elapsed.TotalSeconds -lt 60) {
    try {
        $r = Invoke-WebRequest "http://127.0.0.1:$Port/healthz" -TimeoutSec 3 -UseBasicParsing
        if ($r.StatusCode -eq 200) { $ok = $true; break }
    } catch { }
    if ($p.HasExited) { break }
    Start-Sleep -Milliseconds 800
}
Write-Host ("healthz_200={0} after_s={1:N1} exited={2}" -f $ok, $sw.Elapsed.TotalSeconds, $p.HasExited)

foreach ($ep in @('/readyz', '/queue/status', '/v1/models')) {
    try {
        $r = Invoke-WebRequest "http://127.0.0.1:$Port$ep" -TimeoutSec 5 -UseBasicParsing
        $body = $r.Content
        if ($body.Length -gt 260) { $body = $body.Substring(0, 260) + '...' }
        Write-Host ("{0} -> {1} {2}" -f $ep, $r.StatusCode, $body)
    } catch {
        $code = $_.Exception.Response.StatusCode.value__
        Write-Host ("{0} -> ERR {1} {2}" -f $ep, $code, $_.Exception.Message)
    }
}
Write-Host "---- stderr tail ----"
Get-Content $errLog -Tail 6 -ErrorAction SilentlyContinue
