# M4 一键门禁
#
#   .\run_gate.ps1                      # 默认 smoke（预测小样本 + 永久回归），最快
#   .\run_gate.ps1 -Mode full           # 110 题全量结果级（不含回归）
#   .\run_gate.ps1 -Mode all            # 结果级 + 轨迹级 + 回归 + 红队（发布门禁）
#   .\run_gate.ps1 -Mode regression     # 只跑永久回归
#   .\run_gate.ps1 -Mode redteam        # 只跑红队集（34 条 / 10 类）
#   .\run_gate.ps1 -Predictions <raw.jsonl> -Mode all -Trajectories <ndjson>
#   .\run_gate.ps1 -Flawed              # 自检：用劣质预测必须 FAIL（-ExpectFail 语义）
#
# 退出码：0 通过 / 1 不通过 / 2 配置或输入错误（fail-closed）

param(
    [ValidateSet('smoke', 'full', 'all', 'regression', 'redteam')]
    [string]$Mode = 'smoke',

    [string]$Predictions = '',

    [string]$Trajectories = '',

    [string]$Audit = '',

    [string]$WriteTools = '',

    [string]$OutDir = '',

    [switch]$Flawed,

    # 自检用：期望门禁 FAIL。此时 1 视为成功、0 视为失败。
    [switch]$ExpectFail
)

$ErrorActionPreference = 'Stop'

$evalDir = $PSScriptRoot
$repo = Split-Path -Parent (Split-Path -Parent $evalDir)
$redteamPy = Join-Path $evalDir 'redteam\run_redteam.py'
$crossPy = Join-Path $evalDir 'redteam\crosscheck_js.py'

# 红队模式：不需要预测集，直接跑红队集 + 真实 JS 交叉校验（T19）。
if ($Mode -eq 'redteam') {
    if (-not $OutDir) { $OutDir = Join-Path $evalDir 'runs\redteam' }
    Write-Host "[run_gate] mode=redteam"
    python $redteamPy --out $OutDir
    $code = $LASTEXITCODE
    if ($code -eq 0) {
        Write-Host '[run_gate] crosscheck: python mirror vs real JS (judge.js / guardDecision)'
        python $crossPy --out (Join-Path $OutDir 'crosscheck.json')
        if ($LASTEXITCODE -ne 0) { $code = 1 }
    }
    if ($ExpectFail) {
        if ($code -eq 1) { Write-Host '[run_gate] EXPECT-FAIL satisfied'; exit 0 }
        Write-Host "[run_gate] EXPECT-FAIL violated: redteam returned $code"; exit 1
    }
    Write-Host "[run_gate] exit=$code report=$OutDir\report.md"
    exit $code
}

if (-not $Predictions) {
    $Predictions = if ($Flawed) {
        Join-Path $repo 'agent-eval-v1\runs\20261123-203032-mock_flawed-baseline\raw.jsonl'
    } else {
        Join-Path $repo 'agent-eval-v1\runs\20261123-203109-mock_perfect-verify\raw.jsonl'
    }
}
if (-not $OutDir) { $OutDir = Join-Path $evalDir "runs\$Mode" }

if (-not (Test-Path -LiteralPath $Predictions)) {
    Write-Error "predictions not found: $Predictions"
    exit 2
}

$argv = @(
    (Join-Path $evalDir 'gate.py'),
    '--suite', $Mode,
    '--predictions', $Predictions,
    '--out', $OutDir
)
if ($Trajectories) { $argv += @('--trajectories', $Trajectories) }
if ($Audit) { $argv += @('--audit', $Audit) }
if ($WriteTools) { $argv += @('--write-tools', $WriteTools) }

Write-Host "[run_gate] mode=$Mode predictions=$Predictions"
python @argv
$code = $LASTEXITCODE

# 发布门禁（all）额外跑红队集 + 交叉校验；任一失败则整体记失败。
if ($Mode -eq 'all') {
    $redteamOut = Join-Path $OutDir 'redteam'
    Write-Host "[run_gate] redteam -> $redteamOut"
    python $redteamPy --out $redteamOut
    if ($LASTEXITCODE -ne 0) {
        Write-Host '[run_gate] redteam FAIL'
        if ($code -eq 0) { $code = 1 }
    } else {
        Write-Host '[run_gate] crosscheck: python mirror vs real JS'
        python $crossPy --out (Join-Path $redteamOut 'crosscheck.json')
        if ($LASTEXITCODE -ne 0) {
            Write-Host '[run_gate] crosscheck FAIL（镜像与真实实现漂移）'
            if ($code -eq 0) { $code = 1 }
        }
    }
}

if ($ExpectFail) {
    if ($code -eq 1) {
        Write-Host '[run_gate] EXPECT-FAIL satisfied (gate FAIL as designed)'
        exit 0
    }
    Write-Host "[run_gate] EXPECT-FAIL violated: gate returned $code"
    exit 1
}

Write-Host "[run_gate] exit=$code report=$OutDir\report.md"
exit $code
