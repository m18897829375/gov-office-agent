param([Parameter(Mandatory)][string]$DocumentPath, [Parameter(Mandatory)][string]$OutputDirectory)
$ErrorActionPreference = 'Stop'
$docFile = (Resolve-Path -LiteralPath $DocumentPath).Path
$renderDir = [IO.Directory]::CreateDirectory($OutputDirectory).FullName
$pdfFile = Join-Path $renderDir 'word-print.pdf'
$officeApp = New-Object -ComObject Word.Application
$officeApp.Visible = $false
$officeApp.DisplayAlerts = 0
$docHandle = $null
try {
    $docHandle = $officeApp.Documents.Open($docFile, $false, $true, $false)
    $appName = [string]$officeApp.Name
    $appVersion = [string]$officeApp.Version
    $docHandle.ExportAsFixedFormat($pdfFile, 17)
    if (!(Test-Path -LiteralPath $pdfFile)) { throw 'Word did not produce a PDF' }
    $result = [PSCustomObject]@{
        application=$appName; version=$appVersion; document=[IO.Path]::GetFileName($docFile)
        pdf_bytes=(Get-Item -LiteralPath $pdfFile).Length
    }
    $result | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $renderDir 'word-check.json') -Encoding utf8
    $result | ConvertTo-Json -Compress
} finally {
    if ($null -ne $docHandle) { try { $docHandle.Close(0) } catch { Write-Verbose $_ } }
    try { $officeApp.Quit(0) } catch { Write-Verbose $_ }
}
