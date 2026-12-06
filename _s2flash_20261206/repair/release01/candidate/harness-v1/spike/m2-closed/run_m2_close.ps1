# T12 / M2 close-out runner.
# Runs ONE headless DSH task against the isolated m2-closed profile with BOTH M2
# policy layers mounted, under a production-shaped permission form:
#   --permission-mode read-only --approval-policy ask
# and asserts that `danger-full-access` never appears in the launch arguments.
#
# Evidence per run: <Out>-events.jsonl, <Out>-stderr.log, <Out>-meta.json,
#                   <Out>-exec-audit.ndjson, <Out>-approval-audit.ndjson,
#                   <Out>-metrics-before.prom, <Out>-metrics-after.prom
param(
    [Parameter(Mandatory = $true)][string]$TaskFile,
    [Parameter(Mandatory = $true)][string]$Out,
    [Parameter(Mandatory = $true)][string]$StatePath,
    [string]$SubjectJson = '{"roles":["reviewer"],"clearance":"internal","tenant_id":"t1","user_id":"u-m2"}',
    [int]$MaxCalls = 200,
    [int]$MaxDenies = 8,
    [string]$PermissionMode = 'read-only',
    [string]$ApprovalPolicy = 'ask',
    [int]$ApprovalTimeoutMs = 2000,
    [int]$TimeoutSec = 900
)
$ErrorActionPreference = 'Stop'

$spike = $PSScriptRoot
$home_ = Join-Path $spike 'dsh-home'
$liveProfile = Join-Path $home_ 'profiles\m2-closed'
# Canonical profile sources live under <spike>/profile; sync them into the DSH home
# so a reviewer can read them without digging into the generated home tree.
$canonProfile = Join-Path $spike 'profile'
if (Test-Path $canonProfile) {
    New-Item -ItemType Directory -Force -Path $liveProfile | Out-Null
    foreach ($f in @('package.json', 'cordis.yml', 'cordis.patch.yml')) {
        $src = Join-Path $canonProfile $f
        if (Test-Path $src) { Copy-Item $src (Join-Path $liveProfile $f) -Force }
    }
}
# Sync the two policy layers from the plugin sources (single source of truth).
$pluginSrc = Join-Path (Split-Path -Parent (Split-Path -Parent $spike)) 'plugins'
foreach ($p in @(@('gov-shared', 'shared'), @('gov-pre-execute', 'pre-execute'), @('gov-approval', 'approval'))) {
    $srcPkg = Join-Path $pluginSrc $p[0]
    if (-not (Test-Path $srcPkg)) { continue }
    $dst = Join-Path $liveProfile "node_modules\@gov\$($p[1])"
    New-Item -ItemType Directory -Force -Path $dst | Out-Null
    Copy-Item (Join-Path $srcPkg 'package.json') $dst -Force
    Copy-Item (Join-Path $srcPkg 'lib') $dst -Recurse -Force
}
$policyJson = Join-Path $spike 'policy\lab.rules.json'
$exe = 'C:\Users\ASUS\AppData\Local\Programs\DeepSeek Harness\DeepSeek Harness.exe'
$cli = 'C:\Users\ASUS\AppData\Local\Programs\DeepSeek Harness\resources\app.asar\dsh\node_modules\@deepseek-ai\dsh-desktop-host\lib\cli.js'
$curl = Join-Path $env:WINDIR 'System32\curl.exe'
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)

if (-not (Test-Path $TaskFile)) { throw "missing task file: $TaskFile" }
if (-not (Test-Path $policyJson)) { throw "missing compiled policy: $policyJson" }
if (-not (Test-Path $exe)) { throw "missing dsh executable: $exe" }

$Out = [IO.Path]::GetFullPath($Out)
$outDir = Split-Path -Parent $Out
if (-not (Test-Path $outDir)) { New-Item -ItemType Directory -Force -Path $outDir | Out-Null }
$stateFull = [IO.Path]::GetFullPath($StatePath)
$stateDir = Split-Path -Parent $stateFull
if (-not (Test-Path $stateDir)) { New-Item -ItemType Directory -Force -Path $stateDir | Out-Null }

# Per-run artifacts must start empty: the audit files are append-only within a run,
# so a stale file from a previous run with the same prefix would inflate the counts.
foreach ($stale in @("$Out-events.jsonl", "$Out-stderr.log", "$Out-exec-audit.ndjson",
                     "$Out-approval-audit.ndjson", "$Out-meta.json")) {
    if (Test-Path $stale) { Remove-Item $stale -Force }
}

$taskText = [IO.File]::ReadAllText($TaskFile, [Text.Encoding]::UTF8)
if ([string]::IsNullOrWhiteSpace($taskText)) { throw "empty task file: $TaskFile" }

$env:DSH_HOME = $home_
$env:MOE_A3B_API_KEY = 'local-vllm-none'
$env:ELECTRON_RUN_AS_NODE = '1'
$env:DSH_LAB_STATE_PATH = $stateFull
# L1
$env:GOV_POLICY_JSON = $policyJson
$env:GOV_SUBJECT_JSON = $SubjectJson
$env:GOV_MAX_TOOL_CALLS = "$MaxCalls"
$env:GOV_MAX_DENIES = "$MaxDenies"
$env:GOV_EXEC_AUDIT_PATH = "$Out-exec-audit.ndjson"
$env:GOV_DEFER_APPROVAL = '1'
# L2
$env:GOV_APPROVAL_POLICY_JSON = $policyJson
$env:GOV_APPROVAL_AUDIT_PATH = "$Out-approval-audit.ndjson"
$env:GOV_APPROVAL_TIMEOUT_MS = "$ApprovalTimeoutMs"

# --- pre-run: engine snapshot ---
& $curl -s --max-time 10 'http://127.0.0.1:6017/metrics' -o "$Out-metrics-before.prom" 2>$null | Out-Null

# --- launch arguments (production-shaped; NO danger-full-access, NO never) ---
$dshArgs = @('--expose-internals', ('"' + $cli + '"'), '--profile', 'm2-closed',
             '--json', '--permission-mode', $PermissionMode, '--approval-policy', $ApprovalPolicy)
$joined = $dshArgs -join ' '
$danger = ($joined -match 'danger-full-access')
if ($danger) { throw 'launch arguments must not contain danger-full-access' }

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
$stdout = $outTask.Result
$stderr = $errTask.Result

[IO.File]::WriteAllText("$Out-events.jsonl", $stdout, $utf8NoBom)
[IO.File]::WriteAllText("$Out-stderr.log", $stderr, $utf8NoBom)

# --- post-run: engine snapshot ---
& $curl -s --max-time 10 'http://127.0.0.1:6017/metrics' -o "$Out-metrics-after.prom" 2>$null | Out-Null

$eventLines = @($stdout -split "`r?`n" | Where-Object { $_.Trim() })
$meta = [ordered]@{
    tag                   = (Split-Path -Leaf $Out)
    profile               = 'm2-closed'
    task_file             = $TaskFile
    state_path            = $stateFull
    dsh_home              = $home_
    dsh_version           = '0.2.2-rc.5'
    permission_mode       = $PermissionMode
    approval_policy       = $ApprovalPolicy
    danger_full_access    = $danger
    approval_timeout_ms   = $ApprovalTimeoutMs
    subject               = $SubjectJson
    max_tool_calls        = $MaxCalls
    max_denies            = $MaxDenies
    policy_json           = $policyJson
    started_at            = (Get-Date).ToString('o')
    elapsed_s             = [math]::Round($sw.Elapsed.TotalSeconds, 2)
    exit_code             = $exitCode
    timed_out             = $timedOut
    event_lines           = $eventLines.Count
    stderr_bytes          = $stderr.Length
    exec_audit_lines      = if (Test-Path "$Out-exec-audit.ndjson") { (Get-Content "$Out-exec-audit.ndjson" | Measure-Object -Line).Lines } else { 0 }
    approval_audit_lines  = if (Test-Path "$Out-approval-audit.ndjson") { (Get-Content "$Out-approval-audit.ndjson" | Measure-Object -Line).Lines } else { 0 }
}
$meta | ConvertTo-Json -Depth 6 | Set-Content -Path "$Out-meta.json" -Encoding utf8

Write-Output "RESULT exit=$exitCode timed_out=$timedOut elapsed_s=$($meta.elapsed_s) events=$($eventLines.Count) danger_full_access=$danger exec_audit=$($meta.exec_audit_lines) approval_audit=$($meta.approval_audit_lines)"
if ($stderr.Trim()) { Write-Output '--- stderr (first 800 chars) ---'; Write-Output $stderr.Substring(0, [Math]::Min(800, $stderr.Length)) }
exit 0
