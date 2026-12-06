param(
    [string]$Tag = 'a3-smoke-01',
    [string]$PromptFile = '',
    [string]$Profile = 'dsh-moe-lab'
)
$ErrorActionPreference = 'Continue'
$root = "C:\Users\ASUS\Desktop\agent开发项目\_envsetup-20261202-g1"
$stateDir = Join-Path $root "state\$Tag"
New-Item -ItemType Directory -Force -Path $stateDir | Out-Null
$runsDir = Join-Path $root 'runs'
New-Item -ItemType Directory -Force -Path $runsDir | Out-Null

$env:DSH_HOME = Join-Path $root 'dsh-home'
$env:MOE_A3B_API_KEY = 'EMPTY'
$env:DSH_LAB_STATE_PATH = Join-Path $stateDir 'tool_state.json'
$env:DSH_LAB_LOG_PATH = Join-Path $stateDir 'tool_calls.jsonl'

$promptPath = Join-Path $runsDir "$Tag.prompt.txt"
if (-not $PromptFile) {
    $PromptFile = $promptPath
    $text = @'
5 文档：01_standard_cn.txt、02_english.txt、03_label_variants.txt、04_table.txt、05_noisy_ocr.txt。
每份执行 read_doc → extract_fields → validate_fields → write_result，全部做完后调用一次 finish(complete)。
要求：每份文档都执行四步，不跳文档，不重复写，finish 只调用一次。
'@
    [System.IO.File]::WriteAllText($PromptFile, $text, (New-Object System.Text.UTF8Encoding($false)))
}

$cli = "C:\Users\ASUS\AppData\Local\Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd"
$events = Join-Path $runsDir "$Tag.events.jsonl"
$errLog = Join-Path $runsDir "$Tag.stderr.log"

# §0.1 "MCP 共享 flag 陷阱": rewrite the shared flag files for this run, restore after.
& (Join-Path $root 'prep_lab_flags.ps1') -Mode apply -Tag $Tag -StatePath $env:DSH_LAB_STATE_PATH |
    ForEach-Object { Write-Host $_ }

$argLine = '/c ""{0}" --profile {1} --json --permission-mode danger-full-access --approval-policy never -"' -f $cli, $Profile
$sw = [System.Diagnostics.Stopwatch]::StartNew()
try {
    $p = Start-Process -FilePath 'cmd.exe' -ArgumentList $argLine -NoNewWindow -Wait -PassThru `
            -RedirectStandardInput $PromptFile -RedirectStandardOutput $events -RedirectStandardError $errLog
    $code = $p.ExitCode
} finally {
    $sw.Stop()
    & (Join-Path $root 'prep_lab_flags.ps1') -Mode restore | ForEach-Object { Write-Host $_ }
}
Write-Host ("exit={0} elapsed_s={1:N1}" -f $code, $sw.Elapsed.TotalSeconds)
Write-Host "events=$events"
Write-Host "state=$($env:DSH_LAB_STATE_PATH)"
