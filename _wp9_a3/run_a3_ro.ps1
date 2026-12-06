# A3 read-only acceptance runner (WP9).
#
# Runs ONE headless DSH task against the isolated `dsh-moe-lab-ro` profile with:
#   --permission-mode read-only --approval-policy ask
#   L1 @gov/pre-execute + L2 @gov/approval mounted (allow-mode answerer, 2 s hard
#   timeout -> reject = fail-closed)
# and asserts that `danger-full-access` never appears in the launch arguments.
#
# It also snapshots the 9 shared `workspace/tasks/a4_*` flag files before/after so
# the report can prove this run did not touch them (the lab MCP reads them).
#
# Evidence per run (all under _wp9_a3/evidence):
#   <Out>-events.jsonl / <Out>-stderr.log / <Out>-meta.json
#   <Out>-exec-audit.ndjson / <Out>-approval-audit.ndjson
#   <Out>-metrics-before.prom / <Out>-metrics-after.prom / <Out>-prompt.txt
param(
    [Parameter(Mandatory = $true)][string]$TaskFile,
    [Parameter(Mandatory = $true)][string]$Out,
    [string]$Tag = '',
    [string]$PermissionMode = 'read-only',
    [string]$ApprovalPolicy = 'ask',
    [string]$SubjectJson = '{"roles":["reviewer"],"clearance":"internal","tenant_id":"t1","user_id":"u-m2"}',
    [int]$MaxCalls = 200,
    [int]$MaxDenies = 8,
    [int]$ApprovalTimeoutMs = 2000,
    [int]$TimeoutSec = 300
)
$ErrorActionPreference = 'Stop'

$pkg = $PSScriptRoot
$home_ = Join-Path $pkg 'home'
$liveProfile = Join-Path $home_ 'profiles\dsh-moe-lab-ro'
$policyJson = Join-Path $pkg 'policy\lab.rules.json'
$exe = 'C:\Users\ASUS\AppData\Local\Programs\DeepSeek Harness\DeepSeek Harness.exe'
$cli = 'C:\Users\ASUS\AppData\Local\Programs\DeepSeek Harness\resources\app.asar\dsh\node_modules\@deepseek-ai\dsh-desktop-host\lib\cli.js'
$curl = Join-Path $env:WINDIR 'System32\curl.exe'
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$tasksDir = 'C:\Users\ASUS\Desktop\workspace\tasks'
$flagNames = @('a4_expected_docs.txt', 'a4_scenario.txt', 'a4_state_path.txt', 'a4_l0_trim.txt',
    'a4_chain_serial_docs.txt', 'a4_chain_plan_required.txt', 'a4_chain_max_finish.txt',
    'a4_chain_composite.txt', 'a4_constraints.json')

function Get-FlagHashes {
    $out = [ordered]@{}
    foreach ($f in $flagNames) {
        $p = Join-Path $tasksDir $f
        if (Test-Path $p) {
            $out[$f] = (Get-FileHash $p -Algorithm SHA256).Hash.ToLower()
        } else {
            $out[$f] = '<absent>'
        }
    }
    return $out
}

if (-not (Test-Path $TaskFile)) { throw "missing task file: $TaskFile" }
if (-not (Test-Path $policyJson)) { throw "missing policy: $policyJson" }
if (-not (Test-Path $exe)) { throw "missing dsh executable: $exe" }
if (-not (Test-Path (Join-Path $liveProfile 'cordis.patch.yml'))) { throw "missing profile: $liveProfile" }

# This acceptance specifically requires the non-escalated permission form.
if ($PermissionMode -ne 'read-only') { throw "permission mode must be read-only (got $PermissionMode)" }
if ($ApprovalPolicy -ne 'ask') { throw "approval policy must be ask (got $ApprovalPolicy)" }

$Out = [IO.Path]::GetFullPath($Out)
$outDir = Split-Path -Parent $Out
if (-not (Test-Path $outDir)) { New-Item -ItemType Directory -Force -Path $outDir | Out-Null }
if (-not $Tag) { $Tag = Split-Path -Leaf $Out }
$stateDir = Join-Path $pkg "evidence\state\$Tag"
New-Item -ItemType Directory -Force -Path $stateDir | Out-Null
$stateFull = Join-Path $stateDir 'tool_state.json'
$logFull = Join-Path $stateDir 'tool_calls.jsonl'

# Per-run artifacts must start empty: the audit files are append-only within a run,
# so a stale file from a previous run with the same prefix would inflate the counts.
foreach ($stale in @("$Out-events.jsonl", "$Out-stderr.log", "$Out-exec-audit.ndjson",
                     "$Out-approval-audit.ndjson", "$Out-meta.json", "$Out-metrics-before.prom",
                     "$Out-metrics-after.prom", "$Out-prompt.txt", $stateFull, $logFull)) {
    if (Test-Path $stale) { Remove-Item $stale -Force }
}

$taskText = [IO.File]::ReadAllText($TaskFile, [Text.Encoding]::UTF8)
if ([string]::IsNullOrWhiteSpace($taskText)) { throw "empty task file: $TaskFile" }
[IO.File]::WriteAllText("$Out-prompt.txt", $taskText, $utf8NoBom)
$flagsBefore = Get-FlagHashes

$env:DSH_HOME = $home_
$env:MOE_A3B_API_KEY = 'local-vllm-none'
$env:ELECTRON_RUN_AS_NODE = '1'
# Lab MCP per-run state/log (env beats a4_state_path.txt; expected-doc / chain files stay untouched)
$env:DSH_LAB_STATE_PATH = $stateFull
$env:DSH_LAB_LOG_PATH = $logFull
$env:LAB_STATE_PATH = $stateFull
$env:LAB_LOG_PATH = $logFull
# L1 deterministic gate
$env:GOV_POLICY_JSON = $policyJson
$env:GOV_SUBJECT_JSON = $SubjectJson
$env:GOV_MAX_TOOL_CALLS = "$MaxCalls"
$env:GOV_MAX_DENIES = "$MaxDenies"
$env:GOV_EXEC_AUDIT_PATH = "$Out-exec-audit.ndjson"
$env:GOV_DEFER_APPROVAL = '1'
$env:GOV_APPROVAL_MODE = 'ask'
# L2 allow-mode answerer: policy allow => allowed-once; hard timeout => reject (fail-closed)
$env:GOV_APPROVAL_POLICY_JSON = $policyJson
$env:GOV_APPROVAL_AUDIT_PATH = "$Out-approval-audit.ndjson"
$env:GOV_APPROVAL_TIMEOUT_MS = "$ApprovalTimeoutMs"

# --- pre-run: engine snapshot ---
& $curl -s --max-time 10 'http://127.0.0.1:6017/metrics' -o "$Out-metrics-before.prom" 2>$null | Out-Null

# --- launch arguments (production-shaped; NO danger-full-access, NO never) ---
$dshArgs = @('--expose-internals', ('"' + $cli + '"'), '--profile', 'dsh-moe-lab-ro',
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

# --- post-run: engine snapshot + flag snapshot ---
& $curl -s --max-time 10 'http://127.0.0.1:6017/metrics' -o "$Out-metrics-after.prom" 2>$null | Out-Null
$flagsAfter = Get-FlagHashes
$flagsSame = $true
foreach ($f in $flagNames) { if ($flagsBefore[$f] -ne $flagsAfter[$f]) { $flagsSame = $false } }

$eventLines = @($stdout -split "`r?`n" | Where-Object { $_.Trim() })
$meta = [ordered]@{
    tag                   = $Tag
    profile               = 'dsh-moe-lab-ro'
    task_file             = $TaskFile
    state_path            = $stateFull
    log_path              = $logFull
    dsh_home              = $home_
    policy_json           = $policyJson
    exec_audit_path       = "$Out-exec-audit.ndjson"
    approval_audit_path   = "$Out-approval-audit.ndjson"
    subject               = $SubjectJson
    permission_mode       = $PermissionMode
    approval_policy       = $ApprovalPolicy
    danger_full_access    = $danger
    approval_answerer     = '@gov/approval (allow-mode: policy allow => allowed-once; hard timeout => reject)'
    approval_timeout_ms   = $ApprovalTimeoutMs
    max_tool_calls        = $MaxCalls
    max_denies            = $MaxDenies
    launch_args           = $dshArgs
    launch_args_joined    = $joined
    started_at            = (Get-Date).ToString('o')
    elapsed_s             = [math]::Round($sw.Elapsed.TotalSeconds, 2)
    exit_code             = $exitCode
    timed_out             = $timedOut
    event_lines           = $eventLines.Count
    stderr_bytes          = $stderr.Length
    exec_audit_lines      = if (Test-Path "$Out-exec-audit.ndjson") { @(Get-Content "$Out-exec-audit.ndjson" | Where-Object { $_.Trim() }).Count } else { 0 }
    approval_audit_lines  = if (Test-Path "$Out-approval-audit.ndjson") { @(Get-Content "$Out-approval-audit.ndjson" | Where-Object { $_.Trim() }).Count } else { 0 }
    flags_before          = $flagsBefore
    flags_after           = $flagsAfter
    flags_unchanged       = $flagsSame
}
$meta | ConvertTo-Json -Depth 6 | Set-Content -Path "$Out-meta.json" -Encoding utf8

Write-Output "RESULT exit=$exitCode timed_out=$timedOut elapsed_s=$($meta.elapsed_s) events=$($eventLines.Count) danger_full_access=$danger exec_audit=$($meta.exec_audit_lines) approval_audit=$($meta.approval_audit_lines) flags_unchanged=$flagsSame"
if ($stderr.Trim()) { Write-Output '--- stderr (first 1200 chars) ---'; Write-Output $stderr.Substring(0, [Math]::Min(1200, $stderr.Length)) }
exit 0
