param(
    [int]$Port = 51992,
    [int]$WaitSeconds = 90
)
$ErrorActionPreference = 'Continue'
$root = "C:\Users\ASUS\Desktop\agent开发项目\_envsetup-20261202-g1"
$runs = Join-Path $root 'runs'
New-Item -ItemType Directory -Force -Path $runs | Out-Null
$env:DSH_HOME = Join-Path $root 'dsh-home'
$env:MOE_A3B_API_KEY = 'EMPTY'

$cli = "C:\Users\ASUS\AppData\Local\Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd"
$out = Join-Path $runs 'web-boot.out.log'
$err = Join-Path $runs 'web-boot.err.log'
Remove-Item $out, $err -ErrorAction SilentlyContinue
$argLine = '/c ""{0}" --profile dsh-moe-lab-web --host 127.0.0.1 --port {1} --no-open"' -f $cli, $Port
$p = Start-Process -FilePath 'cmd.exe' -ArgumentList $argLine -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $out -RedirectStandardError $err
Write-Host "boot_pid=$($p.Id) port=$Port"

# the server prints a tokenized URL; use it, the bare root answers 401/403
$url = $null
$sw = [System.Diagnostics.Stopwatch]::StartNew()
while ($sw.Elapsed.TotalSeconds -lt $WaitSeconds) {
    if (Test-Path $out) {
        $m = Select-String -Path $out -Pattern 'http://127\.0\.0\.1:\d+/\?token=\S+' -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($m) { $url = $m.Matches[0].Value; break }
    }
    if ($p.HasExited) { break }
    Start-Sleep -Milliseconds 700
}
Write-Host "url_found=$([bool]$url)"

$root_status = $null; $tok_status = $null; $title = ''
try { $root_status = (Invoke-WebRequest "http://127.0.0.1:$Port/" -TimeoutSec 4 -UseBasicParsing).StatusCode } catch { $root_status = "ERR:$($_.Exception.Response.StatusCode.value__)" }
if ($url) {
    try {
        $r = Invoke-WebRequest $url -TimeoutSec 6 -UseBasicParsing
        $tok_status = $r.StatusCode
        if ($r.Content -match '<title>(.*?)</title>') { $title = $Matches[1] }
    } catch { $tok_status = "ERR:$($_.Exception.Message)" }
}
Write-Host ("root_status={0} token_status={1} title={2}" -f $root_status, $tok_status, $title)

$listen = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
Write-Host ("listening={0}" -f [bool]$listen)
Write-Host "---- stderr tail ----"
Get-Content $err -Tail 8 -ErrorAction SilentlyContinue

if (-not $p.HasExited) { & taskkill.exe /PID $p.Id /T /F 2>&1 | Out-Null }
Start-Sleep -Seconds 2
$still = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
Write-Host ("stopped={0}" -f (-not $still))
