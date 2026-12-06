$ErrorActionPreference = 'Continue'
$roots = @(
    (Join-Path $env:LOCALAPPDATA 'Microsoft\Edge\User Data'),
    (Join-Path $env:LOCALAPPDATA 'Microsoft\Edge Beta\User Data')
)
$rows = @()
foreach ($r in $roots) {
    if (-not (Test-Path $r)) { continue }
    $profiles = @(Get-ChildItem $r -Directory -ErrorAction SilentlyContinue | Where-Object { $_.Name -eq 'Default' -or $_.Name -like 'Profile*' })
    foreach ($p in $profiles) {
        $extRoot = Join-Path $p.FullName 'Extensions'
        if (-not (Test-Path $extRoot)) { continue }
        foreach ($ext in (Get-ChildItem $extRoot -Directory -ErrorAction SilentlyContinue)) {
            foreach ($ver in (Get-ChildItem $ext.FullName -Directory -ErrorAction SilentlyContinue)) {
                $m = Join-Path $ver.FullName 'manifest.json'
                if (-not (Test-Path $m)) { continue }
                try {
                    $j = Get-Content $m -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
                } catch { continue }
                $rows += [pscustomobject]@{
                    Profile = $p.Name
                    Name    = [string]$j.name
                    Version = [string]$j.version
                    Path    = $ver.FullName
                }
            }
        }
    }
}
$rows | Sort-Object Name | Format-Table -AutoSize | Out-String -Width 240
