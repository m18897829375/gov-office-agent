# WP12 一键复核（需先在 18303 起好 `--engine dsh` 的服务）
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File _wp12_gui\scripts\run_accept.ps1
#
# 做的事：
#   1. HTTP 等价模拟 GUI 的「加载样例 → 创建草稿」（会真跑一次 DSH 会话，14–25s）；
#   2. 打印 /v1/scenarios/dsh-sessions 返回；
#   3. 跑离线单测 tests/test_web_dsh.py。

param(
    [string]$BaseUrl = "http://127.0.0.1:18303",
    [switch]$SkipCreate
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $Root
$env:PYTHONUTF8 = "1"
$env:PYTHONPATH = "$Root;$Root\src"

Write-Output "== health =="
try {
    (Invoke-WebRequest "$BaseUrl/v1/healthz" -UseBasicParsing -TimeoutSec 5).StatusCode
} catch {
    Write-Error "服务不可用：$BaseUrl（先起 python scripts\web_server.py --port 18303 --engine dsh ...）"
    exit 2
}

if (-not $SkipCreate) {
    Write-Output "== GUI create（等价点【创建草稿】）=="
    python _wp12_gui\scripts\gui_dsh_accept.py $BaseUrl
}

Write-Output "== dsh-sessions =="
$H = @{ Authorization = "Bearer clerk-key" }
$sessions = Invoke-RestMethod "$BaseUrl/v1/scenarios/dsh-sessions" -Headers $H
$sessions | ConvertTo-Json -Depth 6

Write-Output "== 离线单测 =="
python -m pytest tests/test_web_dsh.py -q
