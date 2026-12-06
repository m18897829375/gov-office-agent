# Run one headless DSH task against the isolated T5 loop-hooks spike home.
# Mirrors the T4 runner (Electron-as-node + cli.js + --profile/--patch/--json).
param(
    [string]$Task = '',
    [string]$TaskFile = '',
    [Parameter(Mandatory = $true)][string]$Out,
    [string]$Patch = '',
    [string]$Mode = 'allow',
    [int]$Max = 0,
    [string]$Tool = '',
    [string]$PermissionMode = 'workspace-write',
    [string]$ApprovalPolicy = 'never',
    [int]$TimeoutSec = 120
)
$ErrorActionPreference = 'Stop'
if (-not $Task -and $TaskFile) { $Task = [IO.File]::ReadAllText($TaskFile, [Text.Encoding]::UTF8) }
if (-not $Task) { throw 'need -Task or -TaskFile' }

$spike  = Split-Path -Parent $PSScriptRoot
$home_  = Join-Path $spike 'dsh-home'
$evid   = Join-Path $spike 'evidence'
$outDir = Split-Path -Parent $Out
if (-not (Test-Path $outDir)) { New-Item -ItemType Directory -Force -Path $outDir | Out-Null }
if (-not (Test-Path $evid))   { New-Item -ItemType Directory -Force -Path $evid | Out-Null }

$exe = 'C:\Users\ASUS\AppData\Local\Programs\DeepSeek Harness\DeepSeek Harness.exe'
$cli = 'C:\Users\ASUS\AppData\Local\Programs\DeepSeek Harness\resources\app.asar\dsh\node_modules\@deepseek-ai\dsh-desktop-host\lib\cli.js'
if (-not (Test-Path $exe)) { throw "missing dsh executable: $exe" }

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$env:DSH_HOME = $home_
$env:MOE_A3B_API_KEY = 'local-vllm-none'
$env:ELECTRON_RUN_AS_NODE = '1'
$env:LOOP_PROBE_LOG = Join-Path $evid 'loop-probe.ndjson'
$env:LOOP_PROBE_MODE = $Mode
$env:LOOP_PROBE_MAX = "$Max"
$env:LOOP_PROBE_TOOL = $Tool

$dshArgs = @('--expose-internals', ('"' + $cli + '"'), '--profile', 't5-spike')
if ($Patch) { $dshArgs += @('--patch', ('"' + $Patch + '"')) }
$dshArgs += @('--json', '--permission-mode', $PermissionMode, '--approval-policy', $ApprovalPolicy)

$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = $exe
$psi.Arguments = ($dshArgs -join ' ')
$psi.WorkingDirectory = 'C:\Users\ASUS\Desktop\agent开发项目'
$psi.UseShellExecute = $false
$psi.RedirectStandardInput = $true
$psi.RedirectStandardOutput = $true
$psi.RedirectStandardError = $true
$psi.StandardOutputEncoding = $utf8NoBom
$psi.StandardErrorEncoding = $utf8NoBom
$psi.CreateNoWindow = $true

$sw = [Diagnostics.Stopwatch]::StartNew()
$p = [System.Diagnostics.Process]::Start($psi)
$outTask = $p.StandardOutput.ReadToEndAsync()
$errTask = $p.StandardError.ReadToEndAsync()
try {
    $bytes = $utf8NoBom.GetBytes($Task)
    $rawIn = $p.StandardInput.BaseStream
    $rawIn.Write($bytes, 0, $bytes.Length)
    $rawIn.Flush()
    $p.StandardInput.Close()
} catch { }

$timedOut = $false
if (-not $p.WaitForExit($TimeoutSec * 1000)) {
    $timedOut = $true
    try { $p.Kill() } catch { }
    $p.WaitForExit(15000) | Out-Null
}
$sw.Stop()
$stdout = $outTask.Result
$stderr = $errTask.Result
$exitCode = if ($timedOut) { -1 } else { $p.ExitCode }

[IO.File]::WriteAllText("$Out-events.jsonl", $stdout, $utf8NoBom)
[IO.File]::WriteAllText("$Out-stderr.log", $stderr, $utf8NoBom)

$meta = [ordered]@{
    tag             = (Split-Path -Leaf $Out)
    profile         = 't5-spike'
    patch           = $Patch
    probe_mode      = $Mode
    probe_max       = $Max
    probe_tool      = $Tool
    permission_mode = $PermissionMode
    approval_policy = $ApprovalPolicy
    dsh_home        = $home_
    started_at      = (Get-Date).ToString('o')
    elapsed_s       = [math]::Round($sw.Elapsed.TotalSeconds, 2)
    exit_code       = $exitCode
    timed_out       = $timedOut
    event_lines     = @($stdout -split "`r?`n" | Where-Object { $_.Trim() }).Count
    stderr_bytes    = $stderr.Length
}
$meta | ConvertTo-Json -Depth 5 | Set-Content -Path "$Out-meta.json" -Encoding utf8

Write-Output "RESULT exit=$exitCode timed_out=$timedOut elapsed_s=$($meta.elapsed_s) events=$($meta.event_lines)"
if ($stderr.Trim()) { Write-Output '--- stderr (first 2000 chars) ---'; Write-Output $stderr.Substring(0, [Math]::Min(2000, $stderr.Length)) }
exit 0