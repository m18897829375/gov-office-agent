# Run one headless DSH task against the isolated T9 E2E home with the
# gov-pre-execute gate mounted. Mirrors the T4/T5 runners.
param(
    [Parameter(Mandatory = $true)][string]$TaskFile,
    [Parameter(Mandatory = $true)][string]$Out,
    [int]$MaxCalls = 50,
    [string]$Subject = '{"roles":["clerk"],"clearance":"public","tenant_id":"t1","user_id":"u-e2e"}',
    [string]$PermissionMode = 'workspace-write',
    [string]$ApprovalPolicy = 'never',
    [int]$TimeoutSec = 120,
    [switch]$NoAudit
)
$ErrorActionPreference = 'Stop'
if (-not (Test-Path $TaskFile)) { throw "missing task file: $TaskFile" }
$task = [IO.File]::ReadAllText($TaskFile, [Text.Encoding]::UTF8)
if ([string]::IsNullOrWhiteSpace($task)) { throw "empty task file: $TaskFile" }

$spike  = Split-Path -Parent $PSScriptRoot
$home_  = Join-Path $spike 'dsh-home'
$evid   = Join-Path $spike 'evidence'
$outDir = Split-Path -Parent $Out
if (-not (Test-Path $outDir)) { New-Item -ItemType Directory -Force -Path $outDir | Out-Null }
if (-not (Test-Path $evid)) { New-Item -ItemType Directory -Force -Path $evid | Out-Null }

$exe = 'C:\Users\ASUS\AppData\Local\Programs\DeepSeek Harness\DeepSeek Harness.exe'
$cli = 'C:\Users\ASUS\AppData\Local\Programs\DeepSeek Harness\resources\app.asar\dsh\node_modules\@deepseek-ai\dsh-desktop-host\lib\cli.js'
if (-not (Test-Path $exe)) { throw "missing dsh executable: $exe" }

$policyJson = Join-Path $spike 'policy\e2e-policy.rules.json'
if (-not (Test-Path $policyJson)) { throw "missing compiled policy: $policyJson" }
$auditPath = Join-Path $evid 'exec-audit.ndjson'
$patch = Join-Path $PSScriptRoot 'patch-pre-execute.yml'

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$env:DSH_HOME = $home_
$env:MOE_A3B_API_KEY = 'local-vllm-none'
$env:ELECTRON_RUN_AS_NODE = '1'
$env:GOV_POLICY_JSON = $policyJson
$env:GOV_SUBJECT_JSON = $Subject
$env:GOV_MAX_TOOL_CALLS = "$MaxCalls"
if ($NoAudit) { Remove-Item Env:GOV_EXEC_AUDIT_PATH -ErrorAction SilentlyContinue }
else { $env:GOV_EXEC_AUDIT_PATH = $auditPath }

$dshArgs = @('--expose-internals', ('"' + $cli + '"'), '--profile', 't9-e2e')
$dshArgs += @('--patch', ('"' + $patch + '"'))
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
    $bytes = $utf8NoBom.GetBytes($task)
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
    profile         = 't9-e2e'
    patch           = $patch
    policy_json     = $policyJson
    subject         = $Subject
    max_calls       = $MaxCalls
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
