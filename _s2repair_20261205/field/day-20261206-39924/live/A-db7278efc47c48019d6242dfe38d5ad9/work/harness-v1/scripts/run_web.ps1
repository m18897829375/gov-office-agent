param(
    [int]$Port = 3082,
    # WP13-B1：产品默认 dsh（真实 DSH 会话）；fixture 仅测试/CI；real 为 dev-only 对照。
    [ValidateSet("dsh", "fixture", "real")]
    [string]$Engine = "dsh",
    # 引擎为 real 时必须显式给 -DevReal（dev-only，不是产品路径）
    [switch]$DevReal
)

$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$env:PYTHONPATH = "$Root;$Root\src"
$env:PYTHONDONTWRITEBYTECODE = "1"

if (-not $env:GOV_SCENARIO_RUN_ROOT) {
    $env:GOV_SCENARIO_RUN_ROOT = Join-Path $Root "runs\web-v1"
}

if (-not $env:GOV_API_KEYS) {
    # 开发演示 key（仅本地；不是生产身份方案）
    $env:GOV_API_KEYS = '{"clerk-key":{"user_id":"clerk-01","tenant_id":"t1","roles":["clerk"],"clearance":"public"},"reviewer-key":{"user_id":"reviewer-01","tenant_id":"t1","roles":["reviewer"],"clearance":"internal"},"admin-key":{"user_id":"admin-01","tenant_id":"t1","roles":["admin"],"clearance":"sensitive"}}'
}

$listener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($listener) {
    Write-Error "端口 $Port 已被占用（pid=$($listener.OwningProcess)）。请先释放，或改 -Port。"
    exit 1
}

Write-Output "UI: http://127.0.0.1:$Port"
Write-Output "run_root: $env:GOV_SCENARIO_RUN_ROOT"
Write-Output "audit: $(Join-Path $env:GOV_SCENARIO_RUN_ROOT 'audit.jsonl')"
Write-Output "review_audit: $(Join-Path $env:GOV_SCENARIO_RUN_ROOT 'review_audit.jsonl')"
Write-Output "engine: $Engine"
Write-Output "keys: clerk-key / reviewer-key / admin-key（仅开发演示）"
if ($Engine -eq "fixture") {
    Write-Output "注意: fixture 仅用于测试/CI，不是产品证据（不会产生 DSH 会话）"
}
if ($Engine -eq "real" -and -not $DevReal) {
    Write-Output "注意: --engine real 是 dev-only 对照实验，需显式 -DevReal 才会启动"
}

$serverArgs = @("scripts\web_server.py", "--port", $Port, "--engine", $Engine)
if ($DevReal) { $serverArgs += "--dev-real" }
python @serverArgs
