# WP9（a2）插件挂载冒烟：**不需要 GPU / 不需要 vLLM**
#
# 原理：L1/L2 插件在 DSH 启动时 `apply()`，第一件事就是写 `plugin-mounted` 审计行；
# 这一步发生在任何 LLM 请求之前。所以把 smoke profile 的 baseURL 指到一个**死端口**
# （127.0.0.1:6099），模型请求必然 TRANSPORT 失败，但插件挂载结果照样可观测。
#
# 用法：
#   pwsh -File _wp9_a2\smoke_mount.ps1                 # 正常路径（应生成两个审计文件）
#   pwsh -File _wp9_a2\smoke_mount.ps1 -BadAuditDir    # 负向：审计目录不存在 → 必须告警
#
# 输出：_wp9_a2/smoke/audit*/{exec-audit.ndjson,approval-audit.ndjson,stdout.jsonl,stderr.log}
param(
    [switch]$BadAuditDir
)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$smokeRoot = Join-Path $PSScriptRoot "smoke"
$sh = Join-Path $smokeRoot "home"
$aud = if ($BadAuditDir) { Join-Path $smokeRoot "audit-negative" } else { Join-Path $smokeRoot "audit" }

if (-not (Test-Path (Join-Path $sh "profiles\smoke\cordis.patch.yml"))) {
    throw "smoke profile missing: run the setup step first (see A2-REPORT.md)"
}
# 每次跑都把 @gov 插件从生产 home 同步过来，保证冒烟验的是**当前**插件代码
$govSrc = Join-Path $repo "dsh\dsh-home\profiles\biz\node_modules\@gov"
$govDst = Join-Path $sh "profiles\smoke\node_modules\@gov"
New-Item -ItemType Directory -Force -Path $govDst | Out-Null
foreach ($pkg in @("pre-execute", "approval", "shared")) {
    $dst = Join-Path $govDst $pkg
    if (Test-Path $dst) { Remove-Item -Recurse -Force $dst }
    Copy-Item -Recurse -Force (Join-Path $govSrc $pkg) $dst
}
New-Item -ItemType Directory -Force -Path $aud | Out-Null
Get-ChildItem $aud -File -ErrorAction SilentlyContinue | Remove-Item -Force

$env:DSH_HOME = $sh
$env:ELECTRON_RUN_AS_NODE = "1"
$env:MOE_A3B_API_KEY = "local-vllm-none"
$env:GOV_POLICY_JSON = "$repo\dsh\policy.dsh.rules.json"
$env:GOV_SUBJECT_JSON = '{"roles":["clerk"],"clearance":"public","tenant_id":"t1","user_id":"clerk-01"}'
$env:GOV_MAX_TOOL_CALLS = "50"
$env:GOV_MAX_DENIES = "8"
$env:GOV_APPROVAL_POLICY_JSON = "$repo\dsh\policy.dsh.rules.json"
$env:GOV_APPROVAL_TIMEOUT_MS = "3000"
$env:GOV_APPROVAL_MODE = "ask"
$env:GOV_DEFER_APPROVAL = "1"
$env:DSH_BIZ_API_BASE = "http://127.0.0.1:6098"
$env:DSH_BIZ_RUN_DIR = "$aud\biz"
$env:DSH_BIZ_LINKS_PATH = "$aud\biz\mcp-links.ndjson"
if ($BadAuditDir) {
    # 目录**故意不存在**：验证插件不再静默吞掉 ENOENT，而是打一行 stderr
    $env:GOV_EXEC_AUDIT_PATH = "$aud\missing-dir\exec-audit.ndjson"
    $env:GOV_APPROVAL_AUDIT_PATH = "$aud\missing-dir\approval-audit.ndjson"
} else {
    $env:GOV_EXEC_AUDIT_PATH = "$aud\exec-audit.ndjson"
    $env:GOV_APPROVAL_AUDIT_PATH = "$aud\approval-audit.ndjson"
}

$exe = "C:\Users\ASUS\AppData\Local\Programs\DeepSeek Harness\DeepSeek Harness.exe"
$cli = "C:\Users\ASUS\AppData\Local\Programs\DeepSeek Harness\resources\app.asar\dsh\node_modules\@deepseek-ai\dsh-desktop-host\lib\cli.js"
"smoke-mount-probe" | Set-Content -Path (Join-Path $aud "prompt.txt") -Encoding utf8

$a = '--expose-internals "' + $cli + '" --profile smoke --json --permission-mode workspace-write --approval-policy ask'
$pr = Start-Process -FilePath $exe -ArgumentList $a -NoNewWindow -PassThru `
    -RedirectStandardInput (Join-Path $aud "prompt.txt") `
    -RedirectStandardOutput (Join-Path $aud "stdout.jsonl") `
    -RedirectStandardError (Join-Path $aud "stderr.log")
if (-not $pr.WaitForExit(90000)) { $pr.Kill(); "TIMEOUT" }
"exit=$($pr.ExitCode)"

$exec = Join-Path $aud "exec-audit.ndjson"
$appr = Join-Path $aud "approval-audit.ndjson"
"exec-audit.ndjson      : $(if (Test-Path $exec) { 'PRESENT' } else { 'MISSING' })"
"approval-audit.ndjson  : $(if (Test-Path $appr) { 'PRESENT' } else { 'MISSING' })"
if (Test-Path $exec) { Get-Content $exec | ForEach-Object { "  exec> $_" } }
if (Test-Path $appr) { Get-Content $appr | ForEach-Object { "  appr> $_" } }
"--- stderr ---"
Get-Content (Join-Path $aud "stderr.log")
