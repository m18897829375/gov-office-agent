# 反向验证（fail-closed）复现脚本
#
# 目的：在等价场景「AGENT_EVAL_ROOT 指向不存在路径 + 无同级 agent-eval-v1 + 无 deploy/bundle 回退」
#       下重跑受影响的 2 个测试文件，预期 **9 passed, 15 skipped**（仍 skip，绝不误跑）。
#
# 做法：把 harness-v1 的 src/tests/eval/policy/pytest.ini 复制到
#       _wp9_skip\failclosed\harness-v1（**不含 deploy/**，父目录也**不含 agent-eval-v1**），
#       在副本里设 env 指向不存在的目录后跑 pytest。
#       副本用完可删；真实 REPO\agent-eval-v1 自始至终不会被创建。
#
# 预期输出末尾：`9 passed, 15 skipped`，15 条 SKIPPED 理由均为
#   「agent-eval-v1 固定预测集缺失（只读依赖）」/「agent-eval-v1 mock run 不存在」。

$ErrorActionPreference = 'Stop'
$src = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path          # ...\harness-v1
$sandbox = Join-Path $src '_wp9_skip\failclosed'
$dst = Join-Path $sandbox 'harness-v1'

if (Test-Path $sandbox) { Remove-Item $sandbox -Recurse -Force }
New-Item -ItemType Directory -Force -Path "$dst\src", "$dst\tests", "$dst\eval", "$dst\policy" | Out-Null
Copy-Item "$src\src\*" "$dst\src\" -Recurse -Force
Copy-Item "$src\tests\*" "$dst\tests\" -Recurse -Force
Copy-Item "$src\eval\*" "$dst\eval\" -Recurse -Force
Copy-Item "$src\policy\*" "$dst\policy\" -Recurse -Force
Copy-Item "$src\pytest.ini" "$dst\pytest.ini" -Force
Get-ChildItem $dst -Recurse -Directory -Filter __pycache__ | Remove-Item -Recurse -Force

Push-Location $dst
try {
    $env:PYTHONPATH = 'src'
    $env:AGENT_EVAL_ROOT = Join-Path $src '_wp9_skip\__no_such_dataset__'
    python -m pytest tests/test_gate.py tests/test_slo.py -q -rs
    "exit code = $LASTEXITCODE"
}
finally {
    Pop-Location
    Remove-Item Env:\AGENT_EVAL_ROOT -ErrorAction SilentlyContinue
}

# 复核：副本树里没有可用的回退目标
"副本 deploy 存在 = {0}" -f (Test-Path "$dst\deploy")
"副本同级 agent-eval-v1 存在 = {0}" -f (Test-Path (Join-Path $sandbox 'agent-eval-v1'))
