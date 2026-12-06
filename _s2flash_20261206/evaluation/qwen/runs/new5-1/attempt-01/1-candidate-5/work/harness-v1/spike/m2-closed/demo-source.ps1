# One-command demo: run our harness plugins inside the LOCAL DSH SOURCE (0.2.2-rc.5)
# and print the observable results (L1 verdicts, tool calls, final answer).
param(
  [string]$Task = 'demo-allow-approve.txt',
  [string]$Out = '',
  [int]$MaxDenies = 8
)
$ErrorActionPreference = 'Stop'
$spike = $PSScriptRoot
$taskPath = Join-Path (Join-Path $spike 'tasks') $Task
if (-not (Test-Path $taskPath)) { throw "task not found: $taskPath" }
if ([string]::IsNullOrWhiteSpace($Out)) {
  $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
  $Out = Join-Path $spike "evidence\demo-source\$stamp"
}
$Out = [IO.Path]::GetFullPath($Out)
New-Item -ItemType Directory -Force -Path (Split-Path $Out) | Out-Null
$state = Join-Path ([IO.Path]::GetDirectoryName($Out)) ("state-" + (Split-Path $Out -Leaf) + "\tool_state.json")

Write-Host "== 1) engine check ==" -ForegroundColor Cyan
try {
  $r = Invoke-WebRequest -Uri 'http://127.0.0.1:6017/v1/models' -TimeoutSec 5 -UseBasicParsing
  Write-Host "  6017 OK ($($r.StatusCode))"
} catch {
  Write-Host "  6017 DOWN. 先恢复隧道:" -ForegroundColor Yellow
  Write-Host '  powershell -File C:\Users\ASUS\Desktop\workspace\start_tunnel_vllm.ps1 -SshPort 31621 -LocalPort 6017'
  exit 2
}

Write-Host "== 2) run through DSH source CLI ==" -ForegroundColor Cyan
Write-Host "  task: $taskPath"
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $spike 'run_m2_close_source.ps1') `
    -TaskFile $taskPath -Out $Out -StatePath $state -MaxDenies $MaxDenies

Write-Host "== 3) L1 verdicts (gov-pre-execute audit) ==" -ForegroundColor Cyan
$audit = "$Out-exec-audit.ndjson"
if (Test-Path $audit) {
  Get-Content $audit | ForEach-Object {
    try { $j = $_ | ConvertFrom-Json } catch { return }
    if ($j.event -eq 'plugin-mounted') { Write-Host ("  mounted  policy_ok={0}  path={1}" -f $j.policy_ok, (Split-Path $j.policy_path -Leaf)) }
    elseif ($j.tool) { Write-Host ("  {0}  {1,-42} {2,-16} {3}" -f $j.ts, $j.tool, $j.verdict, $j.rule) }
  }
} else { Write-Host "  (no audit file)" -ForegroundColor Yellow }

Write-Host "== 4) tool calls / final ==" -ForegroundColor Cyan
$events = "$Out-events.jsonl"
if (Test-Path $events) {
  Get-Content $events | ForEach-Object {
    try { $e = $_ | ConvertFrom-Json } catch { return }
    switch ($e.type) {
      'tool_call'   { Write-Host ("  call    {0}  {1}" -f $e.tool, ($e.input | ConvertTo-Json -Compress -Depth 4)) }
      'tool_result' { Write-Host ("  result  {0}  {1}" -f $e.status, (("" + $e.result) -replace "`n",' | ').Substring(0,[Math]::Min(90,("" + $e.result).Length))) }
      'final'       { Write-Host ("  FINAL   {0}" -f $e.text) -ForegroundColor Green }
    }
  }
}

Write-Host "== 5) artifacts ==" -ForegroundColor Cyan
Write-Host "  events:        $Out-events.jsonl"
Write-Host "  L1 audit:      $Out-exec-audit.ndjson"
Write-Host "  L2 audit:      $Out-approval-audit.ndjson"
Write-Host "  stderr:        $Out-stderr.log"