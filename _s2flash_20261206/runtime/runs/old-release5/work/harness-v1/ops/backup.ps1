# P1-03 ① 备份（Windows 运维入口）—— 薄封装，逻辑全在 ops/backup.py
#
# 为什么还留 .ps1：值班手册里贴的是 PowerShell 命令，直接 `-File ops\backup.ps1`
# 比让人记 python 参数靠谱；参数校验、退出码、结论行都在 Python 里做，
# 这里只做"转发 + 把结论翻译成 PowerShell 退出码"。
#
# 用法：
#   powershell -NoProfile -File ops\backup.ps1                 # daily，保留 7 天
#   powershell -NoProfile -File ops\backup.ps1 -Tier monthly   # 保留 30 天
#   powershell -NoProfile -File ops\backup.ps1 -DryRun         # 只算哈希不落盘
#   powershell -NoProfile -File ops\backup.ps1 -Tier daily -Tag drill1
#
# 本机默认执行策略是 Restricted，直接跑会报 "not digitally signed"。
# 本仓库的脚本不签名，所以值班时用：
#   powershell -NoProfile -ExecutionPolicy Bypass -File ops\backup.ps1
# （Bypass 只作用于这一次进程，不改机器的执行策略。）
#
# 退出码：0 = PASS / 1 = required 源缺失 / 2 = 参数或环境错误
[CmdletBinding()]
param(
  [ValidateSet('daily', 'monthly')]
  [string]$Tier = 'daily',
  [string]$Dest = '',
  [int]$KeepDays = 0,
  [string]$Tag = '',
  [switch]$DryRun,
  [switch]$NoProfile,
  [switch]$Json
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot   # ops/ 的上一级 = harness-v1
$pyScript = Join-Path $PSScriptRoot 'backup.py'
if (-not (Test-Path $pyScript)) { Write-Error "缺少 $pyScript"; exit 2 }

$argv = @($pyScript, '--tier', $Tier)
if ($Dest) { $argv += @('--dest', $Dest) }
if ($KeepDays -gt 0) { $argv += @('--keep-days', "$KeepDays") }
if ($Tag) { $argv += @('--tag', $Tag) }
if ($DryRun) { $argv += '--dry-run' }
if ($NoProfile) { $argv += '--no-profile' }
if ($Json) { $argv += '--json' }

Push-Location $repoRoot
try {
  & python @argv
  $code = $LASTEXITCODE
} finally {
  Pop-Location
}

if ($code -eq 0) {
  Write-Host "[backup.ps1] PASS"
} else {
  Write-Host "[backup.ps1] FAIL (exit=$code) —— 见上方 MISSING/SKIP 行" -ForegroundColor Red
}
exit $code
