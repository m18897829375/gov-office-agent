# 离线安装（Windows 开发机 / 演练用；生产请用 install.sh）
#
#   .\install.ps1 -Target C:\gov\harness -Verify
#   .\install.ps1 -Target C:\gov\harness -Rollback
#
# 安装期**禁止联网**：pip 一律 --no-index --find-links <bundle>\wheels。
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Target,
    [string]$Python = 'python',
    [string]$Bundle = '',
    [switch]$Offline,
    [switch]$Verify,
    [switch]$Rollback,
    [switch]$FailAfterInstall,  # 仅演练用：模拟安装失败以验证回滚
    [switch]$SkipPytest         # 快速自检：跳过 pytest 全量
)

$ErrorActionPreference = 'Stop'
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $Bundle) { $Bundle = Join-Path $scriptDir 'bundle' }
$Target = [IO.Path]::GetFullPath($Target)
$manifestPath = Join-Path $Bundle 'manifest.json'
$tree = Join-Path $Bundle 'tree'
$venv = Join-Path $Target 'venv'
$app = Join-Path $Target 'app'
$backup = Join-Path $Target 'backup'
$infoPath = Join-Path $Target 'install-info.json'
$prevInfoPath = Join-Path $Target 'install-info.prev.json'
$reportPath = Join-Path $Target 'verify-report.json'

function Die([string]$msg) { Write-Host "[install] FAIL: $msg" -ForegroundColor Red; exit 1 }
function Note([string]$msg) { Write-Host "[install] $msg" }

function Get-Sha256([string]$path) {
    (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLower()
}

# ---------------------------------------------------------------- rollback
if ($Rollback) {
    Note "rollback: $Target"
    $prevApp = Join-Path $backup 'app'
    if (-not (Test-Path $prevApp)) { Die "no backup at $prevApp" }
    if (-not (Test-Path $prevInfoPath)) { Die "no $prevInfoPath" }
    if (Test-Path $app) { Remove-Item -LiteralPath $app -Recurse -Force }
    Copy-Item -LiteralPath $prevApp -Destination $app -Recurse -Force
    Copy-Item -LiteralPath $prevInfoPath -Destination $infoPath -Force
    Note "rollback done -> $infoPath"
    exit 0
}

# ---------------------------------------------------------------- preflight
if (-not (Test-Path $manifestPath)) { Die "bundle manifest missing: $manifestPath" }
$manifest = Get-Content $manifestPath -Raw | ConvertFrom-Json
if ($manifest.platform -notlike 'windows-*') {
    Die "REFUSING: bundle platform is '$($manifest.platform)', not windows-x86_64. On Linux use install.sh."
}
$wheels = Join-Path $Bundle $manifest.wheels_dir
if (-not (Test-Path $wheels)) { Die "bundle wheels missing: $wheels" }
if (-not (Test-Path $tree)) { Die "bundle tree missing: $tree" }
if (Get-ChildItem $wheels -Filter *.whl | Where-Object { $_.Name -match 'manylinux' }) {
    Die "REFUSING: wheels dir '$wheels' contains manylinux wheels; wrong profile"
}

$pyVerRaw = & $Python -c "import sys;print('%d.%d' % sys.version_info[:2])" 2>&1
if ($LASTEXITCODE -ne 0) { Die "python not runnable: $Python ($pyVerRaw)" }
$pyVer = [version]$pyVerRaw.Trim()
if ($pyVer -lt [version]'3.11') { Die "python >= 3.11 required, got $pyVer" }

$qualifier = (Split-Path -Qualifier $Target).TrimEnd(':'); if (-not $qualifier) { $qualifier = 'C' }
$freeGb = [math]::Round((Get-PSDrive -Name $qualifier).Free / 1GB, 2)
if ($freeGb -lt 2) { Die "requires >= 2 GB free, have $freeGb GB" }
Note "preflight ok: python $pyVer, free ${freeGb} GB"

New-Item -ItemType Directory -Force -Path $Target | Out-Null

# ---------------------------------------------------------------- backup
$prevInfo = $null
if (Test-Path $infoPath) {
    $prevInfo = Get-Content $infoPath -Raw | ConvertFrom-Json
    if (Test-Path $backup) { Remove-Item -LiteralPath $backup -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $backup | Out-Null
    if (Test-Path $app) { Copy-Item -LiteralPath $app -Destination (Join-Path $backup 'app') -Recurse -Force }
    Copy-Item -LiteralPath $infoPath -Destination $prevInfoPath -Force
    Note "backup saved (previous version: $($prevInfo.app_version))"
}

function Restore-Previous([string]$why) {
    Write-Host "[install] rollback: $why" -ForegroundColor Yellow
    $prevApp = Join-Path $backup 'app'
    if (Test-Path $prevApp) {
        if (Test-Path $app) { Remove-Item -LiteralPath $app -Recurse -Force }
        Copy-Item -LiteralPath $prevApp -Destination $app -Recurse -Force
        if (Test-Path $prevInfoPath) { Copy-Item -LiteralPath $prevInfoPath -Destination $infoPath -Force }
        Write-Host "[install] restored previous app; venv kept at $venv" -ForegroundColor Yellow
    } else {
        Write-Host "[install] no previous app to restore (fresh install)" -ForegroundColor Yellow
    }
}

try {
    # ------------------------------------------------------------ venv
    if (-not (Test-Path (Join-Path $venv 'Scripts\python.exe'))) {
        Note "creating venv: $venv"
        & $Python -m venv $venv
        if ($LASTEXITCODE -ne 0) { throw "venv creation failed" }
    }
    $vpy = Join-Path $venv 'Scripts\python.exe'

    # ------------------------------------------------------------ offline pip
    $reqs = Join-Path $Bundle 'requirements.txt'
    if (-not (Test-Path $reqs)) { throw "bundle requirements.txt missing" }
    $env:PIP_NO_INDEX = '1'
    $env:PIP_DISABLE_PIP_VERSION_CHECK = '1'
    Note "offline install: pip --no-index --find-links wheels -r requirements.txt"
    & $vpy -m pip install --no-index --find-links $wheels -r $reqs --quiet
    if ($LASTEXITCODE -ne 0) { throw "offline pip install failed" }
    if ($env:PIP_NO_INDEX -ne '1') { throw "offline assertion failed: PIP_NO_INDEX" }

    # ------------------------------------------------------------ copy tree
    if (Test-Path $app) { Remove-Item -LiteralPath $app -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $app | Out-Null
    Copy-Item -LiteralPath (Join-Path $tree 'harness-v1') -Destination (Join-Path $app 'harness-v1') -Recurse -Force
    $ae = Join-Path $tree 'agent-eval-v1'
    if (Test-Path $ae) { Copy-Item -LiteralPath $ae -Destination (Join-Path $app 'agent-eval-v1') -Recurse -Force }
    $s3 = Join-Path $tree 's3-eval'
    if (Test-Path $s3) { Copy-Item -LiteralPath $s3 -Destination (Join-Path $app 's3-eval') -Recurse -Force }
    Note "tree copied -> $app"

    # 让装好的 venv 里任何 python 都能 import 我们的包（运维脚本/verify 用）。
    # 否则裸跑 `python -c "import api.app"` 会缺 gov_harness（src 不在 path 上）。
    $site = (& $vpy -c "import sysconfig;print(sysconfig.get_paths()['purelib'])").Trim()
    $pth = Join-Path $site 'gov-harness.pth'
    Set-Content -LiteralPath $pth -Encoding ascii -Value @(
        (Join-Path $app 'harness-v1'),
        (Join-Path $app 'harness-v1\src')
    )
    Note "installed path hook: $pth"

    # ------------------------------------------------------------ DSH 隔离 home
    # dsh/ 已随 tree 入包，但 dsh-home 是**运行期状态**（不进包）：这里按目标机路径部署一份。
    $dshRepo = Join-Path $app 'harness-v1'
    $dshHome = Join-Path $dshRepo 'dsh\dsh-home'
    $env:GOV_DSH_REPO = $dshRepo
    $env:GOV_DSH_HOME = $dshHome
    $setupHome = Join-Path $dshRepo 'dsh\setup_home.py'
    if (-not (Test-Path $setupHome)) { throw "dsh/setup_home.py missing in tree (DSH wiring not packaged)" }
    Note "deploying DSH home: $dshHome (profile biz)"
    & $vpy $setupHome --home $dshHome --json > (Join-Path $Target 'dsh-setup.json')
    if ($LASTEXITCODE -ne 0) { throw "dsh/setup_home.py failed (see $Target\dsh-setup.json)" }
    Note "DSH home ready: $dshHome\profiles\biz"

    if ($FailAfterInstall) { throw "drill: forced failure after install (rollback test)" }

    # ------------------------------------------------------------ install-info
    $manifestSha = Get-Sha256 $manifestPath
    $info = [ordered]@{
        app_version      = 'harness-v1+m6/m7a'
        installed_at     = (Get-Date).ToString('o')
        target           = $Target
        bundle           = (Resolve-Path $Bundle).Path
        manifest_sha256  = $manifestSha
        python           = (& $vpy -c "import sys;print(sys.version.split()[0])")
        python_tag       = (& $vpy -c "import sys;print('cp%d%d' % sys.version_info[:2])")
        platform         = $manifest.platform
        wheels_dir       = $manifest.wheels_dir
        wheels           = (Get-ChildItem $wheels -Filter *.whl | Measure-Object).Count
        previous_version = if ($prevInfo) { $prevInfo.app_version } else { $null }
        dsh_repo         = $dshRepo
        dsh_home         = $dshHome
        dsh_profile      = 'biz'
        dsh_setup_home   = $true
        offline          = $true
    }
    $json = $info | ConvertTo-Json -Depth 5
    [IO.File]::WriteAllText($infoPath, $json, (New-Object System.Text.UTF8Encoding($false)))
    Note "install-info written"

    # systemd 单元是 Linux 生产形态；Windows 演练机只提示，不假装装了。
    Note "systemd units: Linux only (systemd/gov-api.service, gov-web.service); install.sh 负责安装"

    # ------------------------------------------------------------ verify
    if ($Verify) {
        Note "running verify_install.py"
        $vargs = @((Join-Path $scriptDir 'verify_install.py'), '--target', $Target)
        if ($SkipPytest) { $vargs += '--skip-pytest' }
        & $vpy @vargs
        if ($LASTEXITCODE -ne 0) { throw "verify failed (see $reportPath)" }
    }

    Note "install done: $Target (offline, verify=$($Verify.IsPresent))"
    exit 0
}
catch {
    Restore-Previous $_.Exception.Message
    exit 1
}
finally {
    Remove-Item Env:PIP_NO_INDEX -ErrorAction SilentlyContinue
    Remove-Item Env:PIP_DISABLE_PIP_VERSION_CHECK -ErrorAction SilentlyContinue
}
