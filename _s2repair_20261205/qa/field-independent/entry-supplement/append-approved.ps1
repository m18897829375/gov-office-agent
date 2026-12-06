param([Parameter(Mandatory=$true)][string]$ReviewedBody)
$ErrorActionPreference = "Stop"
$target = 'C:/Users/ASUS/Desktop/workspace/tasks/experiment-log.md'
$utf = [Text.UTF8Encoding]::new($false, $true)
$body = $utf.GetString([IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $ReviewedBody).Path)).Trim()
if (-not $body.StartsWith('### E{ID}')) { throw 'Reviewed text must start with ### E{ID}' }
$stream = [IO.File]::Open($target, [IO.FileMode]::Open, [IO.FileAccess]::ReadWrite, [IO.FileShare]::Read)
try {
    $size = $stream.Length
    $prior = [byte[]]::new($size)
    $stream.ReadExactly($prior)
    $originalHash=[Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($prior))
    $old=$utf.GetString($prior)
    $headings=[regex]::Matches($old,'(?m)^#{1,6}\s+(?:\*\*)?E(\d+)(?=[：:、\s（(—-])')
    if ($headings.Count -eq 0) { throw 'No valid experiment headings found' }
    $max=($headings | ForEach-Object {[int]$_.Groups[1].Value} | Measure-Object -Maximum).Maximum
    $next=[int]$max+1
    if ($old.Contains("DSH正式启动入口修正与三组五路小样本复核（2026-12-06）")) { throw 'Experiment already recorded' }
    $section=$body.Replace('{ID}',[string]$next)
    $nl=if ($old.Contains("`r`n")) {"`r`n"} else {"`n"}
    $section=($section -replace '\r?\n',$nl)
    $append=$utf.GetBytes($nl+$nl+$section+$nl)
    $stream.Position=$size
    $stream.Write($append,0,$append.Length)
    $stream.Flush($true)
    $stream.Position=0
    $check=[byte[]]::new($size)
    $stream.ReadExactly($check)
    if ([Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($check)) -ne $originalHash) { throw 'Prefix digest mismatch' }
    $tail=[byte[]]::new($append.Length)
    $stream.ReadExactly($tail)
    if ($utf.GetString($tail) -cne $utf.GetString($append)) { throw 'Appended text mismatch' }
    [pscustomobject]@{experiment="E$next";prior_bytes=$size;prior_sha256=$originalHash;appended_bytes=$append.Length;verified_prefix=$true;readback=$true} | ConvertTo-Json
} finally { $stream.Dispose() }
