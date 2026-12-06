# run_anchor_clean.ps1 - exclusive-window anchor re-run (2026-11-30 19:37+).
# The 19:18-19:25 anchor was polluted by another agent's 71 S3 inference calls on the same
# 6017 (19:18:24-19:28:57), so it is void. This script waits for a cool idle GPU, then runs
# warmup + 3 rounds with a GPU-state sample before and after each round.
param(
    [string]$Base = 'http://127.0.0.1:6017',
    [int]$MaxIdleTempC = 45,
    [int]$Rounds = 3
)
$ErrorActionPreference = 'Stop'
$root = 'C:\Users\ASUS\Desktop\agent开发项目\_envsetup-20261130'
$runs = Join-Path $root 'runs'
$logs = Join-Path $root 'logs'
New-Item -ItemType Directory -Force -Path $runs, $logs | Out-Null
$bench = 'C:\Users\ASUS\Desktop\workspace\bench_moe_concurrency.py'
$py = 'C:\Users\ASUS\AppData\Local\Programs\Python\Python311\python.exe'
$sshKey = Join-Path $env:USERPROFILE '.ssh\autodl_3090'
$gpuLog = Join-Path $logs 'gpu-samples.txt'
$utf8 = New-Object System.Text.UTF8Encoding($false)

function Sample-Gpu([string]$label) {
    $q = & ssh -i $sshKey -p 19130 -o LogLevel=ERROR root@connect.westd.seetacloud.com `
        "nvidia-smi --query-gpu=utilization.gpu,temperature.gpu,clocks.sm,power.draw,memory.used --format=csv,noheader; nvidia-smi --query-gpu=power.limit --format=csv,noheader"
    $line = "$(Get-Date -Format 'HH:mm:ss') $label :: " + (($q -join ' | ').Trim())
    [IO.File]::AppendAllText($gpuLog, $line + "`r`n", $utf8)
    Write-Host $line
    return $q
}

[IO.File]::WriteAllText($gpuLog, "# GPU samples, exclusive anchor re-run`r`n", $utf8)

# 1) wait for a cool, idle GPU
$sw = [System.Diagnostics.Stopwatch]::StartNew()
while ($sw.Elapsed.TotalSeconds -lt 240) {
    $q = Sample-Gpu 'wait-idle'
    $temp = [int](($q[0] -split ',')[1].Trim())
    $util = [int](($q[0] -split ',')[0].Trim().TrimEnd('%'))
    if ($temp -le $MaxIdleTempC -and $util -eq 0) { Write-Host "GPU_COOL temp=$temp util=$util after $([int]$sw.Elapsed.TotalSeconds)s"; break }
    Start-Sleep -Seconds 15
}
Sample-Gpu 'pre-warmup'

# 2) warmup: 2 requests
$warm = Join-Path $runs 'warmup-clean.jsonl'
& $py $bench --base $Base --model moe-a3b --concurrency 1 --input-tokens 8000 `
    --max-tokens 256 --requests-per-concurrency 2 --stagger-ms 50 --task-tail-long --out $warm
Write-Host "warmup_done exit=$LASTEXITCODE"

# 3) three rounds, GPU sampled before/after each
for ($i = 1; $i -le $Rounds; $i++) {
    Sample-Gpu "pre-r$i"
    $out = Join-Path $runs "anchor-clean-r$i.jsonl"
    $rsw = [System.Diagnostics.Stopwatch]::StartNew()
    & $py $bench --base $Base --model moe-a3b --concurrency 1,8 --input-tokens 8000 `
        --max-tokens 256 --requests-per-concurrency 24 --stagger-ms 50 --task-tail-long `
        --out $out --tag "anchor-clean-r$i"
    $rsw.Stop()
    Sample-Gpu "post-r$i"
    Write-Host ("round={0} exit={1} elapsed_s={2:N1} -> {3}" -f $i, $LASTEXITCODE, $rsw.Elapsed.TotalSeconds, $out)
}
Write-Host "CLEAN_ROUNDS_DONE"
