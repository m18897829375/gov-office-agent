# Runs ONE headless DSH task from the LOCAL SOURCE checkout (0.2.2-rc.5) against the
# isolated m2-closed profile, with L1 gov-pre-execute + L2 gov-approval mounted.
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
$sourceRoot = 'C:\Users\ASUS\Desktop\deepseek-harness-master'
$home_ = Join-Path $spike 'dsh-home'
$policyJson = Join-Path $spike 'policy\lab.rules.json'
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)

$stateFull = [IO.Path]::GetFullPath($StatePath)
if (-not (Test-Path (Split-Path -Parent $stateFull))) { New-Item -ItemType Directory -Force -Path (Split-Path -Parent $stateFull) | Out-Null }
foreach ($stale in @("$Out-events.jsonl","$Out-stderr.log","$Out-exec-audit.ndjson","$Out-approval-audit.ndjson","$Out-meta.json")) {
    if (Test-Path $stale) { Remove-Item $stale -Force }
}
$taskText = [IO.File]::ReadAllText($TaskFile, [Text.Encoding]::UTF8)
if ([string]::IsNullOrWhiteSpace($taskText)) { throw "empty task file: $TaskFile" }

$env:DSH_HOME = $home_
$env:MOE_A3B_API_KEY = 'local-vllm-none'
$env:DSH_LAB_STATE_PATH = $stateFull
$env:GOV_POLICY_JSON = $policyJson
$env:GOV_SUBJECT_JSON = $SubjectJson
$env:GOV_MAX_TOOL_CALLS = "$MaxCalls"
$env:GOV_MAX_DENIES = "$MaxDenies"
$env:GOV_EXEC_AUDIT_PATH = "$Out-exec-audit.ndjson"
$env:GOV_DEFER_APPROVAL = '1'
$env:GOV_APPROVAL_POLICY_JSON = $policyJson
$env:GOV_APPROVAL_AUDIT_PATH = "$Out-approval-audit.ndjson"
$env:GOV_APPROVAL_TIMEOUT_MS = "$ApprovalTimeoutMs"

$node = (Get-Command node).Source
$dshArgs = @('--import','tsx/esm','apps/cli/src/bin.ts','--profile','m2-closed','--json',
             '--permission-mode',$PermissionMode,'--approval-policy',$ApprovalPolicy)
$joined = $dshArgs -join ' '
if ($joined -match 'danger-full-access') { throw 'launch arguments must not contain danger-full-access' }

$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = $node
$psi.Arguments = $joined
$psi.WorkingDirectory = $sourceRoot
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
$bytes = $utf8NoBom.GetBytes($taskText)
$rawIn = $p.StandardInput.BaseStream
$rawIn.Write($bytes, 0, $bytes.Length); $rawIn.Flush(); $p.StandardInput.Close()

$timedOut = $false
if (-not $p.WaitForExit($TimeoutSec * 1000)) { $timedOut = $true; try { $p.Kill() } catch {}; $p.WaitForExit(30000) | Out-Null }
$sw.Stop()
$exitCode = if ($timedOut) { -1 } else { $p.ExitCode }
[IO.File]::WriteAllText("$Out-events.jsonl", $outTask.Result, $utf8NoBom)
[IO.File]::WriteAllText("$Out-stderr.log", $errTask.Result, $utf8NoBom)
$eventCount = ((Get-Content "$Out-events.jsonl" -ErrorAction SilentlyContinue) | Measure-Object -Line).Lines
$auditCount = ((Get-Content "$Out-exec-audit.ndjson" -ErrorAction SilentlyContinue) | Measure-Object -Line).Lines
"RESULT exit=$exitCode timed_out=$timedOut elapsed_s=$([math]::Round($sw.Elapsed.TotalSeconds,1)) events=$eventCount exec_audit=$auditCount"