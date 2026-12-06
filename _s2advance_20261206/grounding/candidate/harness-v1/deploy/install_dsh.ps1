# DSH（DeepSeek Harness）离线 payload 安装器（Windows）
#
#   .\install_dsh.ps1 -Payload D:\offline\DeepSeek-Harness-0.2.2-rc.5-portable.zip -Target C:\gov\deepseek-harness
#   .\install_dsh.ps1 -Payload D:\offline\DeepSeek Harness            # 直接给一个已装好的目录
#   .\install_dsh.ps1 -VerifyOnly -Target C:\gov\deepseek-harness      # 只校验版本
#   .\install_dsh.ps1 -Payload ... -EnvFile C:\gov\gov.env             # 顺带写 GOV_DSH_EXE/CLI
#
# **DSH 本体不进 bundle**（约 1.08 GB，bundle 只有几十 MB）：本脚本只负责把已经拿到的
# 离线 payload 装到目标机并校验版本，**不下载、不伪造安装成功**。
#
# 版本口径（ADR 0001）：冻结 0.2.2-rc.5。换版本必须走评测门禁 + 回滚演练。
[CmdletBinding()]
param(
    [string]$Payload = '',
    [string]$Target = 'C:\gov\deepseek-harness',
    [string]$EnvFile = '',
    [switch]$VerifyOnly,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$VersionPin = '0.2.2-rc.5'
$CmdRel = 'resources\app.asar\dsh\node_modules\@deepseek-ai\dsh-desktop-host\lib\cli.js'
$ExeNames = @('DeepSeek Harness.exe', 'deepseek-harness.exe', 'deepseek-harness')

function Note([string]$msg) { Write-Host "[dsh-install] $msg" }
function Fail([string]$msg) { Write-Host "[dsh-install] FAIL: $msg" -ForegroundColor Red; exit 1 }

function Show-Steps {
    Note '如何拿到离线 DSH payload（三选一，均需与目标机同平台）：'
    Note '  1) 从有网的同架构机器安装 0.2.2-rc.5，把安装目录整体打成 zip（推荐：可复算、无安装器参数）'
    Note '     例：Compress-Archive -Path "C:\Users\<user>\AppData\Local\Programs\DeepSeek Harness\*" -DestinationPath D:\offline\dsh-0.2.2-rc.5-win-x64.zip'
    Note '  2) 官方离线安装包（.exe）：本脚本会尝试 NSIS 静默安装 /S；失败则手工安装后加 -VerifyOnly'
    Note '  3) 已装好的目录：直接 -Payload <目录>'
    Note "装好后把 $Target 写进 /etc/gov/gov.env 等价的 Windows env：GOV_DSH_EXE / GOV_DSH_CLI"
    exit 2
}

function Get-DshExe([string]$root) {
    foreach ($n in $ExeNames) {
        $p = Join-Path $root $n
        if (Test-Path -LiteralPath $p) { return $p }
    }
    return $null
}

function Get-DshCli([string]$root) { Join-Path $root $CmdRel }

function Get-DshVersion([string]$exe, [string]$cli) {
    # 桌面版是可执行体是 **GUI 子系统**：PowerShell 的 `&` 不会等待、也捕获不到输出。
    # 用 Start-Process -Wait + 重定向文件（这样才能拿到真实的 rc / stdout）。
    $tag = [guid]::NewGuid().ToString('N')
    $outFile = Join-Path $env:TEMP "dsh-ver-$tag.out"
    $errFile = Join-Path $env:TEMP "dsh-ver-$tag.err"
    $env:ELECTRON_RUN_AS_NODE = '1'
    try {
        $p = Start-Process -FilePath $exe `
            -ArgumentList @('--expose-internals', "`"$cli`"", '--version') `
            -NoNewWindow -Wait -PassThru `
            -RedirectStandardOutput $outFile -RedirectStandardError $errFile
        $rc = $p.ExitCode
        $text = ''
        foreach ($f in @($outFile, $errFile)) {
            if (Test-Path -LiteralPath $f) { $text += (Get-Content -LiteralPath $f -Raw) }
        }
    } finally {
        Remove-Item Env:ELECTRON_RUN_AS_NODE -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath $outFile, $errFile -Force -ErrorAction SilentlyContinue
    }
    $text = $text.Trim()
    $ver = ''
    if ($text -match '(\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?)') { $ver = $Matches[1] }
    return @{ rc = $rc; version = $ver; raw = $text }
}

function Assert-Dsh([string]$root) {
    $exe = Get-DshExe $root
    if (-not $exe) { Fail "找不到 DSH 可执行文件：$root（期望 $($ExeNames -join ' / ')）" }
    $cli = Get-DshCli $root
    $r = Get-DshVersion $exe $cli
    if ($r.rc -ne 0 -or $r.version -ne $VersionPin) {
        $msg = "版本校验失败：rc=$($r.rc) version='$($r.version)' want='$VersionPin'`n" +
               "原始输出：$($r.raw)`n" +
               '如果是 payload 结构不同（例如 Linux 版布局），请手工确认 CLI 调用形态后设 GOV_DSH_EXE/GOV_DSH_CLI。'
        Fail $msg
    }
    Note "版本校验通过：$($r.version)"
    Note "GOV_DSH_EXE=$exe"
    Note "GOV_DSH_CLI=$cli"
    return @{ exe = $exe; cli = $cli }
}

function Update-EnvFile([string]$path, [string]$exe, [string]$cli) {
    $lines = @()
    if (Test-Path -LiteralPath $path) { $lines = @(Get-Content -LiteralPath $path) }
    $drop = @('GOV_DSH_EXE=', 'GOV_DSH_CLI=')
    $kept = $lines | Where-Object { $l = $_.Trim(); -not ($drop | Where-Object { $l.StartsWith($_) }) }
    $kept += "GOV_DSH_EXE=$exe"
    $kept += "GOV_DSH_CLI=$cli"
    $kept | Set-Content -LiteralPath $path -Encoding utf8
    Note "已写入 $path（GOV_DSH_EXE / GOV_DSH_CLI）"
}

# ---------------------------------------------------------------- verify only
if ($VerifyOnly) {
    Note "verify only: $Target"
    Assert-Dsh $Target | Out-Null
    exit 0
}

if (-not $Payload) {
    Note '未提供 -Payload：本包**不含** DSH 本体（约 1.08 GB，独立离线 payload）。'
    Show-Steps
}

if (-not (Test-Path -LiteralPath $Payload)) { Fail "payload 不存在：$Payload" }
$Target = [IO.Path]::GetFullPath($Target)

# ---------------------------------------------------------------- 复制 / 解包 / 安装
if (Test-Path -LiteralPath $Payload -PathType Container) {
    Note "payload 是目录：复制 -> $Target"
    if ((Test-Path -LiteralPath $Target) -and $Force) { Remove-Item -LiteralPath $Target -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $Target | Out-Null
    Copy-Item -Path (Join-Path $Payload '*') -Destination $Target -Recurse -Force
} elseif ($Payload -like '*.zip') {
    Note "payload 是 zip：解包 -> $Target"
    if ((Test-Path -LiteralPath $Target) -and $Force) { Remove-Item -LiteralPath $Target -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $Target | Out-Null
    Expand-Archive -LiteralPath $Payload -DestinationPath $Target -Force
} elseif ($Payload -like '*.exe') {
    $leaf = Split-Path -Leaf $Payload
    if ($leaf -notmatch [regex]::Escape($VersionPin)) {
        Note "WARN: payload 文件名不含 $VersionPin（$leaf）；装完仍会按 --version 校验"
    }
    Note 'payload 是安装器（.exe）：尝试 NSIS 静默安装 /S /D=<target>'
    if ((Test-Path -LiteralPath $Target) -and $Force) { Remove-Item -LiteralPath $Target -Recurse -Force }
    $proc = Start-Process -FilePath $Payload -ArgumentList '/S', "/D=$Target" -Wait -PassThru
    Note "安装器退出码：$($proc.ExitCode)"
} else {
    Fail "不支持的 payload 类型：$Payload（支持 目录 / .zip / .exe）"
}

# ---------------------------------------------------------------- 校验 + 输出 env
$r = Assert-Dsh $Target
if ($EnvFile) { Update-EnvFile $EnvFile $r.exe $r.cli }

Note '完成。记住 DSH 的启动形态（与 dsh/run_task.py 一致）：'
Note "  `$env:ELECTRON_RUN_AS_NODE=1; & '$($r.exe)' --expose-internals '$($r.cli)' --profile biz --json --permission-mode workspace-write --approval-policy ask"
exit 0
