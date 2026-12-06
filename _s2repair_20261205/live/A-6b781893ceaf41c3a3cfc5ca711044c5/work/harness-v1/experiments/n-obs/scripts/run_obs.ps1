# T25 / 对比实验 N：跑一次 headless 并留证据。
#
# 用法：
#   .\run_obs.ps1 -TaskFile tasks\probe.txt -Profile n-obs     -Out results\A-r1
#   .\run_obs.ps1 -TaskFile tasks\probe.txt -Profile n-obs-tel -Out results\B-r1 -OtlpUrl http://127.0.0.1:4318/v1/logs
param(
    [Parameter(Mandatory = $true)][string]$TaskFile,
    [Parameter(Mandatory = $true)][string]$Profile,
    [Parameter(Mandatory = $true)][string]$Out,
    [string]$OtlpUrl = '',
    [string]$PermissionMode = 'workspace-write',
    [string]$ApprovalPolicy = 'never',
    [int]$TimeoutSec = 180
)
$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
$home_ = Join-Path $root 'dsh-home'
$exe = 'C:\Users\ASUS\AppData\Local\Programs\DeepSeek Harness\DeepSeek Harness.exe'
$cli = 'C:\Users\ASUS\AppData\Local\Programs\DeepSeek Harness\resources\app.asar\dsh\node_modules\@deepseek-ai\dsh-desktop-host\lib\cli.js'
$curl = Join-Path $env:WINDIR 'System32\curl.exe'
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)

$Out = [IO.Path]::GetFullPath($Out)
$outDir = Split-Path -Parent $Out
if (-not (Test-Path $outDir)) { New-Item -ItemType Directory -Force -Path $outDir | Out-Null }
foreach ($stale in @("$Out-events.jsonl", "$Out-stderr.log", "$Out-meta.json")) {
    if (Test-Path $stale) { Remove-Item $stale -Force }
}

$env:DSH_HOME = $home_
$env:MOE_A3B_API_KEY = 'local-vllm-none'
$env:ELECTRON_RUN_AS_NODE = '1'
if ($OtlpUrl) { $env:DSH_TELEMETRY_OTLP_URL = $OtlpUrl } else { Remove-Item Env:DSH_TELEMETRY_OTLP_URL -ErrorAction SilentlyContinue }

& $curl -s --max-time 10 'http://127.0.0.1:6017/metrics' -o "$Out-metrics-before.prom" 2>$null | Out-Null

$dshArgs = @('--expose-internals', ('"' + $cli + '"'), '--profile', $Profile,
             '--json', '--permission-mode', $PermissionMode, '--approval-policy', $ApprovalPolicy)
$joined = $dshArgs -join ' '

$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = $exe
$psi.Arguments = $joined
$psi.WorkingDirectory = 'C:\Users\ASUS\Desktop\agent开发项目'
$psi.UseShellExecute = $false
$psi.RedirectStandardInput = $true
$psi.RedirectStandardOutput = $true
$psi.RedirectStandardError = $true
$psi.StandardOutputEncoding = $utf8NoBom
$psi.StandardErrorEncoding = $utf8NoBom
$psi.CreateNoWindow = $true

$taskText = [IO.File]::ReadAllText($TaskFile, [Text.Encoding]::UTF8)
$sw = [Diagnostics.Stopwatch]::StartNew()
$p = [Diagnostics.Process]::Start($psi)
$outTask = $p.StandardOutput.ReadToEndAsync()
$errTask = $p.StandardError.ReadToEndAsync()
try {
    $bytes = $utf8NoBom.GetBytes($taskText)
    $rawIn = $p.StandardInput.BaseStream
    $rawIn.Write($bytes, 0, $bytes.Length)
    $rawIn.Flush()
    $p.StandardInput.Close()
} catch { Write-Warning "stdin write failed: $($_.Exception.Message)" }

$timedOut = $false
if (-not $p.WaitForExit($TimeoutSec * 1000)) {
    $timedOut = $true
    try { $p.Kill() } catch { }
    $p.WaitForExit(30000) | Out-Null
}
$sw.Stop()
$exitCode = if ($timedOut) { -1 } else { $p.ExitCode }
[IO.File]::WriteAllText("$Out-events.jsonl", $outTask.Result, $utf8NoBom)
[IO.File]::WriteAllText("$Out-stderr.log", $errTask.Result, $utf8NoBom)

& $curl -s --max-time 10 'http://127.0.0.1:6017/metrics' -o "$Out-metrics-after.prom" 2>$null | Out-Null

$eventLines = @($outTask.Result -split "`r?`n" | Where-Object { $_.Trim() })
$toolCalls = 0
foreach ($ln in $eventLines) {
    try { $o = $ln | ConvertFrom-Json } catch { continue }
    if ($o.type -eq 'tool_call') { $toolCalls++ }
}
$meta = [ordered]@{
    profile             = $Profile
    task_file           = $TaskFile
    permission_mode     = $PermissionMode
    approval_policy     = $ApprovalPolicy
    otlp_url            = $OtlpUrl
    dsh_home            = $home_
    dsh_version         = '0.2.2-rc.5'
    started_at          = (Get-Date).ToString('o')
    elapsed_s           = [math]::Round($sw.Elapsed.TotalSeconds, 3)
    exit_code           = $exitCode
    timed_out           = $timedOut
    event_lines         = $eventLines.Count
    tool_calls          = $toolCalls
    stderr_bytes        = $errTask.Result.Length
}
$meta | ConvertTo-Json -Depth 6 | Set-Content -Path "$Out-meta.json" -Encoding utf8
Write-Output "RESULT exit=$exitCode timed_out=$timedOut elapsed=$($meta.elapsed_s) events=$($meta.event_lines) tool_calls=$toolCalls"
