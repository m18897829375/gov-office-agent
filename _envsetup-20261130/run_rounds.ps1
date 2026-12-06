# run_rounds.ps1 - additional anchor rounds (E107 precedent: a round that breaks 10%
# must be followed by two more rounds before any verdict).
param([string[]]$Tags = @('anchor-r2','anchor-r3'))
$ErrorActionPreference = 'Stop'
$root = 'C:\Users\ASUS\Desktop\agent开发项目\_envsetup-20261130'
foreach ($t in $Tags) {
    & (Join-Path $root 'run_anchors.ps1') -Tag $t -SkipWarmup | ForEach-Object { Write-Host $_ }
}
Write-Host "ROUNDS_DONE"
