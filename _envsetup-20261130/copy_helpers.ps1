# Copy the 2026-11-29 launcher/helper scripts into _envsetup-20261130 and repoint
# every absolute path at the new directory. Keeps the 1129 originals untouched.
$ErrorActionPreference = 'Stop'
$old = 'C:\Users\ASUS\Desktop\agent开发项目\_envsetup-20261129'
$new = 'C:\Users\ASUS\Desktop\agent开发项目\_envsetup-20261130'

$map = @(
    @{ src = 'prep_lab_flags.ps1'; dst = 'prep_lab_flags.ps1' },
    @{ src = 'run_a3.ps1';         dst = 'run_a3.ps1' },
    @{ src = 'analyze_a3.py';      dst = 'analyze_a3.py' },
    @{ src = 'start_pacer.ps1';    dst = 'start_pacer.ps1' }
)

foreach ($m in $map) {
    $src = Join-Path $old $m.src
    $dst = Join-Path $new $m.dst
    $bytes = [IO.File]::ReadAllBytes($src)
    $bom = ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF)
    $txt = [IO.File]::ReadAllText($src, [Text.Encoding]::UTF8)
    $txt = $txt -replace [regex]::Escape('_envsetup-20261129'), '_envsetup-20261130'
    # start_pacer.ps1 keeps its own defaults; only the root path changes.
    [IO.File]::WriteAllText($dst, $txt, (New-Object System.Text.UTF8Encoding($false)))
    $dbytes = [IO.File]::ReadAllBytes($dst)
    $dbom = ($dbytes.Length -ge 3 -and $dbytes[0] -eq 0xEF -and $dbytes[1] -eq 0xBB -and $dbytes[2] -eq 0xBF)
    Write-Output ("{0,-20} src={1}B bom={2} -> dst={3}B bom={4}" -f $m.dst, $bytes.Length, $bom, $dbytes.Length, $dbom)
}

Write-Output "--- residual 20261129 references (must be empty except comments that mention it historically) ---"
Get-ChildItem $new -Filter *.ps1 | ForEach-Object {
    Select-String -Path $_.FullName -Pattern '20261129' -SimpleMatch | ForEach-Object { "$($_.Filename):$($_.LineNumber): $($_.Line.Trim())" }
}
Get-ChildItem $new -Filter *.py | ForEach-Object {
    Select-String -Path $_.FullName -Pattern '20261129' -SimpleMatch | ForEach-Object { "$($_.Filename):$($_.LineNumber): $($_.Line.Trim())" }
}
Write-Output "DONE"
