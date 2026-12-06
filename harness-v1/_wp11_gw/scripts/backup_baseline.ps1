# 备份 P1-01 触碰/依赖的既有文件（只读快照 + sha256 清单）
# 本任务未修改任何既有文件；快照用于对账“改动前后一致”。

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $root
$dest = Join-Path $root "_wp11_gw\backup\baseline"
New-Item -ItemType Directory -Force $dest | Out-Null

$files = @(
  "policy/policy.yaml",
  "policy/tools.yaml",
  "policy/policy.rules.json",
  "src/gov_harness/gateway.py",
  "src/gov_harness/state.py",
  "src/gov_harness/journal.py",
  "src/gov_harness/fact.py",
  "src/gov_harness/compensate.py",
  "src/gov_harness/registry.py",
  "src/gov_harness/models.py",
  "src/gov_harness/cli.py",
  "tests/conftest.py",
  "tests/test_scenario_pipeline.py",
  "mcp/README.md",
  "dsh/profile/cordis.patch.yml"
)

$manifest = @()
foreach ($rel in $files) {
  $src = Join-Path $root $rel
  $target = Join-Path $dest $rel
  New-Item -ItemType Directory -Force (Split-Path -Parent $target) | Out-Null
  Copy-Item -Force $src $target
  $hash = (Get-FileHash -Algorithm SHA256 $src).Hash.ToLower()
  $manifest += [ordered]@{ path = $rel; sha256 = $hash; bytes = (Get-Item $src).Length }
}
$json = [ordered]@{
  collected_at = (Get-Date).ToString("o")
  note = "P1-01 builder 未修改既有文件；本快照采集于 23:09，采集时其他并发工作流已修改 src/gov_harness/gateway.py 与 api/app.py、api/auth.py（见 _wp11_gw/external-changes.json），快照仅用于记录采集时状态"
  files = $manifest
}
$json | ConvertTo-Json -Depth 4 | Set-Content -Encoding UTF8 (Join-Path $root "_wp11_gw\backup\manifest.json")
Write-Host "[backup] $($manifest.Count) files -> $dest"
