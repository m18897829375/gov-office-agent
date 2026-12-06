# P1-01 一键复跑：版本漂移 → 崩溃演练 → 拒绝风暴 → 门禁 → 全量 pytest
# 输出统一落到 _wp11_gw/raw/；各命令退出码会影响最终脚本退出码。

$ErrorActionPreference = "Continue"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $root
$env:PYTHONPATH = "src"
$raw = Join-Path $root "_wp11_gw\raw"
New-Item -ItemType Directory -Force $raw | Out-Null

$failed = @()

Write-Host "== 1/6 version registry --check =="
python tools/version_registry.py --check 2>&1 | Tee-Object (Join-Path $raw "versions-check.txt")
if ($LASTEXITCODE -ne 0) { $failed += "version_registry" }

Write-Host "== 2/6 crash recovery drill =="
python tools/crash_recovery_drill.py --json 2>&1 | Tee-Object (Join-Path $raw "crash-drill.json")
if ($LASTEXITCODE -ne 0) { $failed += "crash_recovery_drill" }

Write-Host "== 3/6 deny storm drill =="
python tools/deny_storm_drill.py --json 2>&1 | Tee-Object (Join-Path $raw "deny-storm.json")
if ($LASTEXITCODE -ne 0) { $failed += "deny_storm_drill" }

Write-Host "== 4/6 regression gate (quick: parity + regressions; pytest 在下一步单独跑) =="
python tools/regression_gate.py --skip-pytest --json --out (Join-Path $raw "gate-quick.json") 2>&1 | Tee-Object (Join-Path $raw "gate-quick.json.stdout")
if ($LASTEXITCODE -ne 0) { $failed += "regression_gate" }

Write-Host "== 5/6 standalone pytest (raw tail) =="
python -m pytest -q 2>&1 | Tee-Object (Join-Path $raw "pytest-full.txt")
if ($LASTEXITCODE -ne 0) { $failed += "pytest" }

Write-Host "== 6/6 FastMCP 1.27.0 underscore probe =="
python _wp11_gw\scripts\probe_fastmcp_underscore.py 2>&1 | Tee-Object (Join-Path $raw "fastmcp-underscore.txt")
if ($LASTEXITCODE -ne 0) { $failed += "fastmcp_probe" }

if ($failed.Count -gt 0) {
  Write-Host "[run_all] FAIL: $($failed -join ', ')"
  exit 1
}
Write-Host "[run_all] PASS (all steps exit 0)"
