# Run one headless DSH task against the isolated T4 spike home.
# Mirrors the proven H0 launcher (Electron-as-node + cli.js + --profile/--patch/--json)
# but keeps every artifact under harness-v1/spike/approval-answerer/evidence.
param(
    [Parameter(Mandatory = $true)][string]$Task,
    [Parameter(Mandatory = $true)][string]$Out,
    [string]$PermissionMode = 'read-only',
    [string]$ApprovalPolicy = 'ask',
    [string]$Patch = '',
    [string]$ProbeMode = 'reject',
    [int]$TimeoutSec = 120
)
$ErrorActionPreference = 'Stop'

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
$env:PROBE_MODE = $ProbeMode
$env:ANSWERER_PROBE_LOG = Join-Path $evid 'answerer-probe.ndjson'
$env:PROBE_DUMP = Join-Path $evid 'mcp-env'

$dshArgs = @('--expose-internals', ('"' + $cli + '"'), '--profile', 't4-spike')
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
$p = [Diagnostics.Process]::Start($psi)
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
    tag               = (Split-Path -Leaf $Out)
    profile           = 't4-spike'
    patch             = $Patch
    permission_mode   = $PermissionMode
    approval_policy   = $ApprovalPolicy
    probe_mode        = $ProbeMode
    dsh_home          = $home_
    started_at        = (Get-Date).ToString('o')
    elapsed_s         = [math]::Round($sw.Elapsed.TotalSeconds, 2)
    exit_code         = $exitCode
    timed_out         = $timedOut
    event_lines       = @($stdout -split "`r?`n" | Where-Object { $_.Trim() }).Count
    stderr_bytes      = $stderr.Length
}
$meta | ConvertTo-Json -Depth 5 | Set-Content -Path "$Out-meta.json" -Encoding utf8

Write-Output "RESULT exit=$exitCode timed_out=$timedOut elapsed_s=$($meta.elapsed_s) events=$($meta.event_lines)"
if ($stderr.Trim()) { Write-Output '--- stderr (first 1600 chars) ---'; Write-Output $stderr.Substring(0, [Math]::Min(1600, $stderr.Length)) }
exit 0
