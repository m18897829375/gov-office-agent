$ErrorActionPreference = 'Continue'
$root = Join-Path $env:LOCALAPPDATA 'Microsoft\Edge\User Data\Default\Extensions'
$out = @()
foreach ($ext in (Get-ChildItem $root -Directory -ErrorAction SilentlyContinue)) {
    foreach ($ver in (Get-ChildItem $ext.FullName -Directory -ErrorAction SilentlyContinue)) {
        $mPath = Join-Path $ver.FullName 'manifest.json'
        if (-not (Test-Path $mPath)) { continue }
        try { $j = Get-Content $mPath -Raw -ErrorAction Stop | ConvertFrom-Json } catch { continue }
        $name = [string]$j.name
        $desc = [string]$j.description
        $locale = [string]$j.default_locale
        if ($name -like '__MSG_*' -and $locale) {
            $msgPath = Join-Path $ver.FullName ("_locales\$locale\messages.json")
            if (Test-Path $msgPath) {
                try {
                    $msgs = Get-Content $msgPath -Raw | ConvertFrom-Json
                    $key = ($name -replace '^__MSG_', '' -replace '__$', '')
                    if ($msgs.$key) { $name = [string]$msgs.$key.message }
                    $dkey = ($desc -replace '^__MSG_', '' -replace '__$', '')
                    if ($desc -like '__MSG_*' -and $msgs.$dkey) { $desc = [string]$msgs.$dkey.message }
                } catch { }
            }
        }
        $hosts = @(); if ($j.host_permissions) { $hosts = @($j.host_permissions) }
        $perms = @(); if ($j.permissions) { $perms = @($j.permissions) }
        $bg = ''
        if ($j.background) { if ($j.background.service_worker) { $bg = 'sw:' + $j.background.service_worker } elseif ($j.background.scripts) { $bg = 'page:' + ($j.background.scripts -join ',') } elseif ($j.background.page) { $bg = 'page:' + $j.background.page } }
        $out += [pscustomobject]@{
            Id = $ext.Name
            Version = $ver.Name
            Name = $name
            Bg = $bg
            Hosts = ($hosts -join ' ')
            Desc = $desc
        }
    }
}
$out | Sort-Object Name | Format-List | Out-String -Width 240
