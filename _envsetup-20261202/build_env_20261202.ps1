# build_env_20261202.ps1 - create _envsetup-20261202 (new instance 48873) from the
# _envsetup-20261130 snapshot: DSH home + three lab profiles + local tooling.
# All text written as UTF-8 WITHOUT BOM (a BOM breaks DSH's JSON.parse on package.json).
$ErrorActionPreference = 'Stop'
$old = 'C:\Users\ASUS\Desktop\agent开发项目\_envsetup-20261130'
$new = 'C:\Users\ASUS\Desktop\agent开发项目\_envsetup-20261202'
$utf8 = New-Object System.Text.UTF8Encoding($false)

$profiles = @('dsh-moe-lab', 'dsh-moe-lab-web', 'dsh-moe-lab-pacer')
$pkgFiles = @('package.json', 'cordis.yml', 'cordis.patch.yml', 'pnpm-workspace.yaml')

foreach ($dir in @('', 'state', 'state\default', 'state\web', 'sessions', 'logs', 'storages', 'runs', 'flags', 'evidence')) {
    $t = if ($dir) { Join-Path $new $dir } else { $new }
    New-Item -ItemType Directory -Force -Path $t | Out-Null
}

# ---- 1. DSH home skeleton -------------------------------------------------
$homeOld = Join-Path $old 'dsh-home'
$homeNew = Join-Path $new 'dsh-home'
foreach ($dir in @('', 'state', 'state\default', 'state\web', 'sessions', 'logs', 'storages')) {
    $t = if ($dir) { Join-Path $homeNew $dir } else { $homeNew }
    New-Item -ItemType Directory -Force -Path $t | Out-Null
}
foreach ($f in @('.credentials.yaml', '.anonymous-user-id')) {
    $src = Join-Path $homeOld $f
    if (Test-Path $src) {
        Copy-Item $src (Join-Path $homeNew $f) -Force
        Write-Output "copied $f"
    }
}
$wsrc = Join-Path $homeOld 'storages\workspace.json'
if (Test-Path $wsrc) {
    $w = (Get-Content $wsrc -Raw) -replace [regex]::Escape('_envsetup-20261130'), '_envsetup-20261202'
    [IO.File]::WriteAllText((Join-Path $homeNew 'storages\workspace.json'), $w, $utf8)
    Write-Output "rewrote storages/workspace.json"
}

foreach ($n in $profiles) {
    $srcDir = Join-Path $homeOld "profiles\$n"
    $dstDir = Join-Path $homeNew "profiles\$n"
    New-Item -ItemType Directory -Force -Path $dstDir | Out-Null
    foreach ($f in $pkgFiles) {
        $src = Join-Path $srcDir $f
        if (-not (Test-Path $src)) { continue }
        $txt = (Get-Content $src -Raw) -replace [regex]::Escape('_envsetup-20261130'), '_envsetup-20261202'
        [IO.File]::WriteAllText((Join-Path $dstDir $f), $txt, $utf8)
    }
    Write-Output "built profile $n"
}

# ---- 2. local tooling -----------------------------------------------------
$scripts = @(
    'start_tunnel_6017.ps1', 'start_tunnel_6017.cmd', 'start_pacer.ps1',
    'prep_lab_flags.ps1', 'run_a3.ps1', 'analyze_a3.py',
    'run_anchors.ps1', 'compare_anchors.py', 'evidence.sh', 'versions.sh', 'wait_health.sh'
)
foreach ($s in $scripts) {
    $src = Join-Path $old $s
    if (-not (Test-Path $src)) { Write-Output "MISSING $s"; continue }
    $txt = (Get-Content $src -Raw) -replace [regex]::Escape('_envsetup-20261130'), '_envsetup-20261202' `
                                -replace '19130', '48873'
    [IO.File]::WriteAllText((Join-Path $new $s), $txt, $utf8)
    Write-Output "copied $s"
}

# ---- 3. audits ------------------------------------------------------------
Write-Output "--- BOM audit (must all be NO_BOM) ---"
foreach ($n in $profiles) {
    foreach ($f in $pkgFiles) {
        $p = Join-Path $homeNew "profiles\$n\$f"
        if (-not (Test-Path $p)) { continue }
        $b = [IO.File]::ReadAllBytes($p)
        $bom = ($b.Length -ge 3 -and $b[0] -eq 0xEF -and $b[1] -eq 0xBB -and $b[2] -eq 0xBF)
        Write-Output ("{0}/{1} bytes={2} bom={3}" -f $n, $f, $b.Length, $(if ($bom) { 'HAS_BOM' } else { 'NO_BOM' }))
    }
}
Write-Output "--- residual old-instance references (expect none) ---"
Get-ChildItem $new -Recurse -File -Include *.ps1, *.cmd, *.py, *.json, *.yml, *.yaml -ErrorAction SilentlyContinue |
    Select-String -Pattern '20261130|19130' -SimpleMatch -ErrorAction SilentlyContinue |
    ForEach-Object { "{0}:{1}" -f $_.Filename, $_.LineNumber }
Write-Output "DONE"
