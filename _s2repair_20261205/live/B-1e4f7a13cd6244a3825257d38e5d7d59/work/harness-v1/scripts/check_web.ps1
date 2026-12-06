# 观测 Web 冒烟：起一个临时 web_server（挂 /obs/** 与 /timeline），打三个端点，再收摊。
#
# 为什么不用一行 Start-Process：
#   - `python` 可能解析到 Microsoft Store 的占位程序（WindowsApps\python.exe）而直接失败；
#   - 端口被上次没杀干净的进程占着时 uvicorn 会立刻退出，一行式只会得到"连接不上"；
#   - 工作目录不对时 `obs\obs-dsh.db` 找不到，服务在 startup 就抛错。
# 本脚本对这三种情况都会把真正的原因打出来。
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\check_web.ps1
#   powershell ... -File scripts\check_web.ps1 -Port 3099 -Db obs\obs.db -RunDir runs\e2e\d1-real-001
param(
    [int]$Port = 3089,
    [string]$Db = 'obs\obs-dsh.db',
    [string]$RunDir = 'runs\e2e\d3-final-check',
    [int]$WaitSec = 25
)
$ErrorActionPreference = 'Stop'

function Fail([string]$msg) {
    Write-Host "[FAIL] $msg" -ForegroundColor Red
    exit 1
}

# --- 1. 定位仓库根 + python ---
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $scriptDir
Set-Location $root

$candidates = @(
    (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311\python.exe'),
    (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe')
)
$python = $null
foreach ($c in $candidates) { if (Test-Path $c) { $python = $c; break } }
if (-not $python) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notmatch 'WindowsApps') { $python = $cmd.Source }
}
if (-not $python) { Fail "找不到可用的 python.exe（已尝试 Python311/312 与 PATH；WindowsApps 占位程序不算）" }
Write-Host "[ok] python = $python"

# --- 2. 预检输入 ---
if (-not (Test-Path $Db)) { Fail "db 不存在：$Db（先跑 obs\ingest.py）" }
if ($RunDir -and -not (Test-Path $RunDir)) { Fail "run 目录不存在：$RunDir" }
Write-Host "[ok] db = $Db ; run-dir = $RunDir"

# --- 3. 挑一个空闲端口（-Port 被占就往后找） ---
function Test-PortFree([int]$p) {
    $l = $null
    try {
        $l = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, $p)
        $l.Start(); return $true
    } catch { return $false } finally { if ($l) { try { $l.Stop() } catch {} } }
}
$start = $Port
while (-not (Test-PortFree $Port)) {
    $Port++
    if ($Port -gt $start + 20) { Fail "端口 $start..$($start+20) 全被占用" }
}
if ($Port -ne $start) { Write-Host "[warn] 端口 $start 被占用，改用 $Port" -ForegroundColor Yellow }

# --- 4. 起服务（带 stdout/stderr 捕获，失败时能看出原因） ---
$outFile = Join-Path $env:TEMP "obs-web-$Port.out.log"
$errFile = Join-Path $env:TEMP "obs-web-$Port.err.log"
Remove-Item $outFile, $errFile -ErrorAction SilentlyContinue

$args = @('scripts\web_server.py', '--port', "$Port", '--obs-db', $Db)
if ($RunDir) { $args += @('--obs-run-dir', $RunDir) }

$proc = Start-Process -FilePath $python -ArgumentList $args -WorkingDirectory $root `
    -RedirectStandardOutput $outFile -RedirectStandardError $errFile -PassThru -NoNewWindow
Write-Host "[ok] 启动 pid=$($proc.Id) port=$Port"

$ok = $true
try {
    # --- 5. 等端口就绪（而不是盲等 6 秒） ---
    $ready = $false
    for ($i = 0; $i -lt $WaitSec * 4; $i++) {
        Start-Sleep -Milliseconds 250
        if ($proc.HasExited) { break }
        if (-not (Test-PortFree $Port)) { $ready = $true; break }
    }
    if (-not $ready) {
        $err = if (Test-Path $errFile) { (Get-Content $errFile -Raw) } else { '' }
        if ($proc.HasExited) { Fail "服务已退出（exit=$($proc.ExitCode)）。stderr:`n$err" }
        Fail "等 ${WaitSec}s 还没监听 $Port。stderr:`n$err"
    }

    $base = "http://127.0.0.1:$Port"

    # --- 6. 三个端点 ---
    $traces = Invoke-WebRequest "$base/obs/traces?limit=3" -UseBasicParsing -TimeoutSec 20
    $tj = $traces.Content | ConvertFrom-Json
    Write-Host ("[PASS] GET /obs/traces        status={0} count={1} total={2}" -f `
        $traces.StatusCode, $tj.count, $tj.total)

    $qs = [System.Uri]::EscapeDataString($RunDir)
    $alerts = Invoke-WebRequest "$base/obs/alerts?run_dir=$qs" -UseBasicParsing -TimeoutSec 30
    $aj = $alerts.Content | ConvertFrom-Json
    Write-Host ("[PASS] GET /obs/alerts        status={0} ok={1}" -f $alerts.StatusCode, $aj.ok)
    foreach ($a in $aj.alerts) {
        $skipped = ($a.evidence.PSObject.Properties.Name -contains 'skipped')
        $state = if ($a.ok) { if ($skipped) { 'SKIP' } else { 'PASS' } } else { 'FAIL' }
        Write-Host ("         - {0,-26} {1,-4} value={2}" -f $a.name, $state, $a.value)
        if ($skipped) { Write-Host ("           skipped: {0}" -f $a.evidence.skipped) -ForegroundColor Yellow }
        if (-not $a.ok) { $ok = $false }
    }

    $timeline = Invoke-WebRequest "$base/timeline" -UseBasicParsing -TimeoutSec 20
    Write-Host ("[PASS] GET /timeline          status={0} bytes={1}" -f `
        $timeline.StatusCode, $timeline.RawContentLength)

    Write-Host ""
    Write-Host "浏览器打开： $base/timeline   （左侧选 trace，右侧看七层树）" -ForegroundColor Green
    Write-Host "注意：本脚本结束时会把服务关掉；要自己点页面，请改成手动起服务："
    Write-Host "  $python scripts\web_server.py --port $Port --obs-db $Db --obs-run-dir $RunDir"
}
finally {
    if ($proc -and -not $proc.HasExited) {
        Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
        Write-Host "[ok] 已停止 pid=$($proc.Id)"
    }
}

if (-not $ok) { exit 1 }
Write-Host "[结论] PASS" -ForegroundColor Green
exit 0
