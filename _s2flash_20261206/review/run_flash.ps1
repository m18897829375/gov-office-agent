# Start one approved local office wave. The API credential is provided only in process memory.
[CmdletBinding()]
param([Parameter(Mandatory)][string[]]$WaveArgs)
$ErrorActionPreference = 'Stop'
$launchScript = Join-Path (Split-Path $PSScriptRoot) 'runtime/wave.py'
if (!(Test-Path -LiteralPath $launchScript -PathType Leaf)) { throw 'Flash wave entry point is unavailable.' }
$saved = [Environment]::GetEnvironmentVariable('DEEPSEEK_API_KEY', 'Process')
$secret = $null
try {
    if (-not $saved) {
        $taskFile = Join-Path $env:TEMP 's2-flash-01a249ed-20261206.dpapi'
        $secret = ConvertTo-SecureString ([IO.File]::ReadAllText($taskFile))
        $env:DEEPSEEK_API_KEY = [Net.NetworkCredential]::new('', $secret).Password
    }
    & python -B -X utf8 -u $launchScript @WaveArgs
    $processResult = $LASTEXITCODE
} finally {
    [Environment]::SetEnvironmentVariable('DEEPSEEK_API_KEY', $saved, 'Process')
    if ($secret) { $secret.Dispose() }
}
exit $processResult
