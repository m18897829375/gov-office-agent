# build_profiles.ps1 - create _envsetup-20261130/dsh-home from the 20261129 snapshot.
# Copies the three lab profiles and rewrites every absolute path to the new home.
# Writes all text as UTF-8 WITHOUT BOM (experiment-log 2026-11-29 §5 pitfall #2:
# a BOM makes DSH's JSON.parse fail on package.json).
$ErrorActionPreference = 'Stop'
$old = 'C:\Users\ASUS\Desktop\agent开发项目\_envsetup-20261129\dsh-home'
$new = 'C:\Users\ASUS\Desktop\agent开发项目\_envsetup-20261130\dsh-home'
$utf8 = New-Object System.Text.UTF8Encoding($false)

$profiles = @('dsh-moe-lab', 'dsh-moe-lab-web', 'dsh-moe-lab-pacer')
$files = @('package.json', 'cordis.yml', 'cordis.patch.yml', 'pnpm-workspace.yaml')

foreach ($dir in @('', 'state', 'state\default', 'state\web', 'sessions', 'logs', 'storages')) {
    $t = if ($dir) { Join-Path $new $dir } else { $new }
    New-Item -ItemType Directory -Force -Path $t | Out-Null
}

# skeleton files (no secrets: .credentials.yaml holds only a browser-session grant)
foreach ($f in @('.credentials.yaml', '.anonymous-user-id')) {
    $src = Join-Path $old $f
    if (Test-Path $src) {
        Copy-Item $src (Join-Path $new $f) -Force
        Write-Output "copied $f"
    }
}
$wsrc = Join-Path $old 'storages\workspace.json'
if (Test-Path $wsrc) {
    $w = (Get-Content $wsrc -Raw) -replace [regex]::Escape('_envsetup-20261129'), '_envsetup-20261130'
    [IO.File]::WriteAllText((Join-Path $new 'storages\workspace.json'), $w, $utf8)
    Write-Output "rewrote storages/workspace.json"
}

foreach ($n in $profiles) {
    $srcDir = Join-Path $old "profiles\$n"
    $dstDir = Join-Path $new "profiles\$n"
    New-Item -ItemType Directory -Force -Path $dstDir | Out-Null
    foreach ($f in $files) {
        $src = Join-Path $srcDir $f
        if (-not (Test-Path $src)) { continue }
        $txt = Get-Content $src -Raw
        $txt = $txt -replace [regex]::Escape('_envsetup-20261129'), '_envsetup-20261130'
        # profile display name stays identical (it IS the experiment-log §0.1 name);
        # only the on-disk home changes.
        [IO.File]::WriteAllText((Join-Path $dstDir $f), $txt, $utf8)
    }
    Write-Output "built profile $n"
}

# BOM audit
Write-Output "--- BOM audit (must all be NO_BOM) ---"
foreach ($n in $profiles) {
    foreach ($f in $files) {
        $p = Join-Path $new "profiles\$n\$f"
        if (-not (Test-Path $p)) { continue }
        $b = [IO.File]::ReadAllBytes($p)
        $bom = ($b.Length -ge 3 -and $b[0] -eq 0xEF -and $b[1] -eq 0xBB -and $b[2] -eq 0xBF)
        Write-Output ("{0}/{1} bytes={2} bom={3}" -f $n, $f, $b.Length, $(if ($bom) { 'HAS_BOM' } else { 'NO_BOM' }))
    }
}
Write-Output "--- residual 20261129 references in profiles ---"
Select-String -Path (Join-Path $new 'profiles\*\*') -Pattern '20261129' -SimpleMatch -ErrorAction SilentlyContinue |
    ForEach-Object { $_.Line }
Write-Output "DONE"
