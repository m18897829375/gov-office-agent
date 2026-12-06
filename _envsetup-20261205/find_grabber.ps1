$ErrorActionPreference = 'Continue'
$hits = @()
foreach ($base in @("$env:USERPROFILE\Desktop", "$env:USERPROFILE\Downloads", "$env:USERPROFILE\Documents")) {
    if (-not (Test-Path $base)) { continue }
    $hits += Get-ChildItem $base -Recurse -Force -Include *.crx,*.zip,*.xpi -ErrorAction SilentlyContinue |
        Where-Object { $_.Length -lt 20MB } | Select-Object -First 40 @{n='Path';e={$_.FullName}},Length
}
"---- crx/zip on Desktop/Downloads/Documents ----"
$hits | Format-Table -AutoSize | Out-String -Width 200

"---- dirs/files matching gpu|autodl|抢|qiang ----"
foreach ($base in @("$env:USERPROFILE\Desktop", "$env:USERPROFILE\Downloads", "$env:USERPROFILE\Documents", $env:LOCALAPPDATA)) {
    if (-not (Test-Path $base)) { continue }
    Get-ChildItem $base -Recurse -Force -Depth 4 -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match 'gpu|autodl|qiang|抢' } |
        Select-Object -First 30 FullName | Format-Table -AutoSize | Out-String -Width 200
}

"---- edge unpacked extensions in Preferences ----"
$pref = Join-Path $env:LOCALAPPDATA 'Microsoft\Edge\User Data\Default\Preferences'
if (Test-Path $pref) {
    $p = Get-Content $pref -Raw -ErrorAction SilentlyContinue | ConvertFrom-Json -ErrorAction SilentlyContinue
    if ($p.extensions.settings) {
        foreach ($prop in $p.extensions.settings.PSObject.Properties) {
            $v = $prop.Value
            if ($v.path) { "{0}  path={1}  name={2}" -f $prop.Name, $v.path, $v.manifest.name }
        }
    }
}
