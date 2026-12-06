# Run one headless DSH task against the isolated T10 E2E home with BOTH M2 plugin
# layers mounted (gov-pre-execute = L1, gov-approval = L2).
# Mirrors the T4/T5/T9 runners.
param(
    [Parameter(Mandatory = $true)][string]$TaskFile,
    [Parameter(Mandatory = $true)][string]$Out,
    [string]$Subject = '',
    [int]$MaxCalls = 50,
    [string]$PermissionMode = 'read-only',
    [string]$ApprovalPolicy = 'ask',
    [string]$ApprovalPolicyJson = '',
    [int]$ApprovalTimeoutMs = 2000,
    [int]$ApprovalTestDelayMs = 0,
    [string]$VerifyPath = '',
    [string]$PreserveDir = '',
    [int]$TimeoutSec = 120
)
$ErrorActionPreference = 'Stop'
if (-not (Test-Path $TaskFile)) { throw "missing task file: $TaskFile" }
$task = [IO.File]::ReadAllText($TaskFile, [Text.Encoding]::UTF8)
if ([string]::IsNullOrWhiteSpace($task)) { throw "empty task file: $TaskFile" }

$spike  = Split-Path -Parent $PSScriptRoot
$home_  = Join-Path $spike 'dsh-home'
$evid   = Join-Path $spike 'evidence'
if (-not [IO.Path]::IsPathRooted($Out)) { $Out = Join-Path (Get-Location).Path $Out }
$Out = [IO.Path]::GetFullPath($Out)
$outDir = Split-Path -Parent $Out
if (-not (Test-Path $outDir)) { New-Item -ItemType Directory -Force -Path $outDir | Out-Null }
if (-not (Test-Path $evid)) { New-Item -ItemType Directory -Force -Path $evid | Out-Null }

$exe = 'C:\Users\ASUS\AppData\Local\Programs\DeepSeek Harness\DeepSeek Harness.exe'
$cli = 'C:\Users\ASUS\AppData\Local\Programs\DeepSeek Harness\resources\app.asar\dsh\node_modules\@deepseek-ai\dsh-desktop-host\lib\cli.js'
if (-not (Test-Path $exe)) { throw "missing dsh executable: $exe" }

$policyJson = Join-Path $spike 'policy\e2e-policy.rules.json'
if (-not (Test-Path $policyJson)) { throw "missing compiled policy: $policyJson" }
$execAudit = "$Out-exec-audit.ndjson"
$approvalAudit = "$Out-approval-audit.ndjson"
# 插件进程里 path 按 DSH 的 WorkingDirectory 解析；这里统一转成绝对路径，避免落进错误目录。
$patch = Join-Path $PSScriptRoot 'patch-m2-approval.yml'

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$env:DSH_HOME = $home_
$env:MOE_A3B_API_KEY = 'local-vllm-none'
$env:ELECTRON_RUN_AS_NODE = '1'
# L1
$env:GOV_POLICY_JSON = $policyJson
# subject 优先用参数；否则沿用父进程的 GOV_SUBJECT_JSON（避免 Windows 命令行把 JSON 引号剥掉）
if ($Subject) { $env:GOV_SUBJECT_JSON = $Subject }
if (-not $env:GOV_SUBJECT_JSON) { throw 'missing subject: pass -Subject or set GOV_SUBJECT_JSON' }
$env:GOV_MAX_TOOL_CALLS = "$MaxCalls"
$env:GOV_EXEC_AUDIT_PATH = $execAudit
$env:GOV_DEFER_APPROVAL = '1'
# L2
if (-not $ApprovalPolicyJson) { $ApprovalPolicyJson = $policyJson }
if ($ApprovalPolicyJson) { $env:GOV_APPROVAL_POLICY_JSON = $ApprovalPolicyJson }
else { Remove-Item Env:GOV_APPROVAL_POLICY_JSON -ErrorAction SilentlyContinue }
$env:GOV_APPROVAL_AUDIT_PATH = $approvalAudit
$env:GOV_APPROVAL_TIMEOUT_MS = "$ApprovalTimeoutMs"
# 仅 E2E 故障注入：人为让 L2 裁决变慢，以证明 2 s 硬超时端到端成立（生产必须为 0）
$env:GOV_APPROVAL_TEST_DELAY_MS = "$ApprovalTestDelayMs"

$dshArgs = @('--expose-internals', ('"' + $cli + '"'), '--profile', 't10-e2e')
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

# ---- 产物落地核验（可选）：存在性 + 哈希 + 内容，并把产物保存到证据目录 ----
$verify = $null
if ($VerifyPath) {
    $vp = $VerifyPath
    if (-not [IO.Path]::IsPathRooted($vp)) { $vp = Join-Path (Get-Location).Path $vp }
    $vp = [IO.Path]::GetFullPath($vp)
    if (Test-Path -LiteralPath $vp) {
        $fi = Get-Item -LiteralPath $vp
        $content = [IO.File]::ReadAllText($vp, [Text.Encoding]::UTF8)
        $verify = [ordered]@{
            path    = $vp
            exists  = $true
            bytes   = $fi.Length
            sha256  = (Get-FileHash -LiteralPath $vp -Algorithm SHA256).Hash.ToLower()
            content = $content
        }
        if ($PreserveDir) {
            $pd = $PreserveDir
            if (-not [IO.Path]::IsPathRooted($pd)) { $pd = Join-Path (Get-Location).Path $pd }
            New-Item -ItemType Directory -Force -Path $pd | Out-Null
            $dst = Join-Path $pd $fi.Name
            Copy-Item -LiteralPath $vp -Destination $dst -Force
            $verify.preserved = $dst
        }
    } else {
        $verify = [ordered]@{ path = $vp; exists = $false }
    }
}

[IO.File]::WriteAllText("$Out-events.jsonl", $stdout, $utf8NoBom)
[IO.File]::WriteAllText("$Out-stderr.log", $stderr, $utf8NoBom)

$meta = [ordered]@{
    tag                  = (Split-Path -Leaf $Out)
    profile              = 't10-e2e'
    patch                = $patch
    policy_json          = $policyJson
    approval_policy_json = if ($ApprovalPolicyJson) { $ApprovalPolicyJson } else { $policyJson }
    subject              = $env:GOV_SUBJECT_JSON
    max_calls            = $MaxCalls
    permission_mode      = $PermissionMode
    approval_policy      = $ApprovalPolicy
    approval_timeout_ms  = $ApprovalTimeoutMs
    approval_test_delay_ms = $ApprovalTestDelayMs
    verify               = $verify
    dsh_home             = $home_
    started_at           = (Get-Date).ToString('o')
    elapsed_s            = [math]::Round($sw.Elapsed.TotalSeconds, 2)
    exit_code            = $exitCode
    timed_out            = $timedOut
    event_lines          = @($stdout -split "`r?`n" | Where-Object { $_.Trim() }).Count
    stderr_bytes         = $stderr.Length
}
$meta | ConvertTo-Json -Depth 5 | Set-Content -Path "$Out-meta.json" -Encoding utf8

Write-Output "RESULT exit=$exitCode timed_out=$timedOut elapsed_s=$($meta.elapsed_s) events=$($meta.event_lines)"
if ($stderr.Trim()) { Write-Output '--- stderr (first 2000 chars) ---'; Write-Output $stderr.Substring(0, [Math]::Min(2000, $stderr.Length)) }
exit 0
