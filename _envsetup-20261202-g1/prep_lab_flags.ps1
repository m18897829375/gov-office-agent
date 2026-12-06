# Write/restore the deterministic-lab shared flag files for one lab run.
# The Python MCP server reads env first, then these files override it for
# scenario / expected docs / L0 trim / chain switches, so every run must write
# them before the run and restore them afterwards (experiment-log §0.1
# "MCP 共享 flag 陷阱").
#
# Modes:
#   apply   - snapshot the current files into flags\originals (once) and write
#             this run's values
#   restore - copy flags\originals back
#   check   - print the current values, change nothing
param(
    [ValidateSet('apply', 'restore', 'check')]
    [string]$Mode = 'apply',
    [string]$StatePath = '',
    [string]$Tag = 'run',
    [string]$ExpectedDocs = '01_standard_cn.txt,02_english.txt,03_label_variants.txt,04_table.txt,05_noisy_ocr.txt',
    [string]$Scenario = 'normal',
    [int]$L0Trim = 0,
    [int]$SerialDocs = 0,
    [int]$PlanRequired = 0,
    [int]$MaxFinish = 3,
    [int]$Composite = 0
)
$ErrorActionPreference = 'Stop'
$tasks = 'C:\Users\ASUS\Desktop\workspace\tasks'
$root = "C:\Users\ASUS\Desktop\agent开发项目\_envsetup-20261202-g1"
$originals = Join-Path $root 'flags\originals'
$appliedRoot = Join-Path $root 'flags\applied'

$flagNames = @('a4_expected_docs.txt', 'a4_scenario.txt', 'a4_state_path.txt', 'a4_l0_trim.txt',
    'a4_chain_serial_docs.txt', 'a4_chain_plan_required.txt', 'a4_chain_max_finish.txt',
    'a4_chain_composite.txt', 'a4_constraints.json')

$utf8 = New-Object System.Text.UTF8Encoding($false)
function Write-Flag([string]$name, [string]$value) {
    [IO.File]::WriteAllText((Join-Path $tasks $name), $value, $utf8)
}

function Show-Flags {
    foreach ($f in $flagNames) {
        $p = Join-Path $tasks $f
        if (Test-Path $p) {
            $v = (Get-Content $p -Raw).Trim() -replace "`r`n", ' | '
            Write-Output ("{0} = {1}" -f $f, $v)
        } else {
            Write-Output ("{0} = <absent>" -f $f)
        }
    }
}

switch ($Mode) {
    'check' { Show-Flags }

    'restore' {
        if (-not (Test-Path $originals)) { throw "no snapshot at $originals" }
        foreach ($f in $flagNames) {
            $src = Join-Path $originals $f
            if (Test-Path $src) { Copy-Item $src (Join-Path $tasks $f) -Force }
        }
        Write-Output "flags_restored from=$originals"
    }

    'apply' {
        if (-not $StatePath) { throw '-StatePath is required for apply' }
        $docs = @($ExpectedDocs.Split(',') | ForEach-Object { $_.Trim() } | Where-Object { $_ })
        if ($docs.Count -eq 0) { throw 'ExpectedDocs resolved to an empty list' }

        # snapshot the pristine files exactly once, so restore is always possible
        if (-not (Test-Path $originals)) {
            New-Item -ItemType Directory -Force -Path $originals | Out-Null
            foreach ($f in $flagNames) {
                $src = Join-Path $tasks $f
                if (Test-Path $src) { Copy-Item $src (Join-Path $originals $f) -Force }
            }
            Write-Output "flags_snapshot=created dir=$originals"
        }

        Write-Flag 'a4_expected_docs.txt' (($docs -join "`r`n") + "`r`n")
        Write-Flag 'a4_scenario.txt' ($Scenario + "`r`n")
        Write-Flag 'a4_state_path.txt' ($StatePath + "`r`n")
        Write-Flag 'a4_l0_trim.txt' ("$L0Trim`r`n")
        Write-Flag 'a4_chain_serial_docs.txt' ("$SerialDocs`r`n")
        Write-Flag 'a4_chain_plan_required.txt' ("$PlanRequired`r`n")
        Write-Flag 'a4_chain_max_finish.txt' ("$MaxFinish`r`n")
        Write-Flag 'a4_chain_composite.txt' ("$Composite`r`n")
        # a4_constraints.json is deliberately left untouched (baseline parity: C2=false).

        $applied = Join-Path $appliedRoot $Tag
        New-Item -ItemType Directory -Force -Path $applied | Out-Null
        foreach ($f in $flagNames) {
            $src = Join-Path $tasks $f
            if (Test-Path $src) { Copy-Item $src (Join-Path $applied $f) -Force }
        }
        Write-Output "flags_written tag=$Tag docs=$($docs.Count) state=$StatePath applied_snapshot=$applied"
    }
}
