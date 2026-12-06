# 启动一个交互式 DSH Web（源码 0.2.2-rc.5 + m2-gw profile：L1 策略/审计 + MCP 实验工具）
# L2 故意不挂载：L1 返回 defer 后由 Web UI 弹审批，人工点"允许/拒绝"。
param(
  [int]$Port = 3081,
  [string]$Policy = 'C:\Users\ASUS\Desktop\agent开发项目\harness-v1\spike\policy\interactive.rules.json'
)
$ErrorActionPreference = 'Stop'
$spike = 'C:\Users\ASUS\Desktop\agent开发项目\harness-v1\spike'
$source = 'C:\Users\ASUS\Desktop\deepseek-harness-master'
$home_ = Join-Path $spike 'm2-gw\dsh-home'
$ev = Join-Path $spike 'm2-gw\evidence'
New-Item -ItemType Directory -Force -Path $ev | Out-Null
$audit = Join-Path $ev 'exec-audit.ndjson'
if (Test-Path $audit) { Remove-Item $audit -Force }

$env:DSH_HOME = $home_
$env:MOE_A3B_API_KEY = 'local-vllm-none'
$env:DSH_LAB_STATE_PATH = Join-Path $ev 'lab-state.json'
$env:DSH_CTRL_STATE_DIR = Join-Path $ev 'state'
$env:GOV_POLICY_JSON = $Policy
$env:GOV_SUBJECT_JSON = '{"roles":["reviewer"],"clearance":"internal","tenant_id":"t1","user_id":"u-web"}'
$env:GOV_MAX_TOOL_CALLS = '200'
$env:GOV_MAX_DENIES = '8'
$env:GOV_EXEC_AUDIT_PATH = $audit
$env:GOV_DEFER_APPROVAL = '1'
$env:GOV_APPROVAL_MODE = 'ask'
$env:DSH_PERMISSION_MODE = 'read-only'

$node = (Get-Command node).Source
$args = @('--import','tsx/esm','apps/cli/src/bin.ts','--profile','m2-gw')
if ($Port -gt 0) { $args += @('--port', "$Port") }
$log = Join-Path $ev 'web-stdout.log'
$errlog = Join-Path $ev 'web-stderr.log'

Write-Host "DSH_HOME   = $home_"
Write-Host "policy    = $Policy"
Write-Host "audit     = $audit"
Write-Host "launching: node $($args -join ' ')"
$p = Start-Process -FilePath $node -ArgumentList $args -WorkingDirectory $source `
  -RedirectStandardOutput $log -RedirectStandardError $errlog -PassThru -NoNewWindow
Write-Host "pid = $($p.Id) ; 等待 URL..."

$url = $null
for ($i = 0; $i -lt 120; $i++) {
  Start-Sleep -Seconds 1
  if (Test-Path $log) {
    $m = Select-String -Path $log -Pattern 'http://(127\.0\.0\.1|localhost):\d+' -ErrorAction SilentlyContinue | Select-Object -Last 1
    if ($m) { $url = $m.Matches[0].Value; break }
  }
  if (Test-Path $errlog) {
    $bad = Select-String -Path $errlog -Pattern 'Error:|EADDRINUSE|Cannot find' -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($bad) { Write-Host "stderr: $($bad.Line)" -ForegroundColor Yellow }
  }
}
if ($url) {
  Write-Host ""
  Write-Host "交互界面: $url" -ForegroundColor Green
  Write-Host "审批：让模型调用 write_result 时会弹 '允许/拒绝'（L1 defer → UI）"
  Write-Host "实时看裁决: Get-Content -Wait `"$audit`""
  Write-Host "停止：Stop-Process -Id $($p.Id)"
} else {
  Write-Host "未捕获到 URL，查看日志：" -ForegroundColor Yellow
  Write-Host "  $log"
  Write-Host "  $errlog"
}


