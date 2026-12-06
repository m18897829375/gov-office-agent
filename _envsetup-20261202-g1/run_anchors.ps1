# run_anchors.ps1 - WP0 step 7: warm up 2 requests, then run the c1,c8 anchor grid.
# Same protocol as the E92/E99/E100/E125 anchors: 8000 input tokens, 256 max tokens,
# 24 requests per concurrency cell, 50 ms stagger, long-task tail, rule +-10%.
param(
    [string]$Base = 'http://127.0.0.1:6017',
    [string]$Tag = 'anchor-r1',
    [int]$Rounds = 1,
    [switch]$SkipWarmup
)
$ErrorActionPreference = 'Stop'
$root = 'C:\Users\ASUS\Desktop\agent开发项目\_envsetup-20261202-g1'
$runs = Join-Path $root 'runs'
New-Item -ItemType Directory -Force -Path $runs | Out-Null
$bench = 'C:\Users\ASUS\Desktop\workspace\bench_moe_concurrency.py'
$py = 'C:\Users\ASUS\AppData\Local\Programs\Python\Python311\python.exe'

if (-not $SkipWarmup) {
    $warm = Join-Path $runs 'warmup.jsonl'
    & $py $bench --base $Base --model moe-a3b --concurrency 1 --input-tokens 8000 `
        --max-tokens 256 --requests-per-concurrency 2 --stagger-ms 50 --task-tail-long `
        --out $warm
    Write-Host "warmup_done exit=$LASTEXITCODE -> $warm"
}

for ($i = 1; $i -le $Rounds; $i++) {
    $tag = if ($Rounds -eq 1) { $Tag } else { "$Tag-$i" }
    $out = Join-Path $runs "$tag.jsonl"
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    & $py $bench --base $Base --model moe-a3b --concurrency 1,8 --input-tokens 8000 `
        --max-tokens 256 --requests-per-concurrency 24 --stagger-ms 50 --task-tail-long `
        --out $out --tag $tag
    $sw.Stop()
    Write-Host ("round={0} tag={1} exit={2} elapsed_s={3:N1} -> {4}" -f $i, $tag, $LASTEXITCODE, $sw.Elapsed.TotalSeconds, $out)
}
