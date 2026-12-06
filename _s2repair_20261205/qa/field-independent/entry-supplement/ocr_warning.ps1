param([Parameter(Mandatory=$true)][string]$InputList,[Parameter(Mandatory=$true)][string]$OutputFile)
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Storage.Streams.IRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime]
$method=[System.WindowsRuntimeSystemExtensions].GetMethods()|Where-Object {$_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetGenericArguments().Count -eq 1 -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'}|Select-Object -First 1
function ReadResult($operation,$resultType){
 $task=$method.MakeGenericMethod($resultType).Invoke($null,@($operation));$task.Wait();$task.Result
}
$engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
$rows=@()
foreach($f in (Get-Content -Raw -Encoding utf8 -LiteralPath $InputList|ConvertFrom-Json)){
 try{
  $file=ReadResult ([Windows.Storage.StorageFile]::GetFileFromPathAsync($f)) ([Windows.Storage.StorageFile])
  $stream=ReadResult ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
  $decoder=ReadResult ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
  $bitmap=ReadResult ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
  $ocr=ReadResult ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
  $text=$ocr.Text -replace '\s',''
  $rows+=@([pscustomobject]@{screenshot=$f;recognized_chars=$text.Length;interruption_shown=$text.Contains('生成异常');recovered_draft_shown=$text.Contains('已找回');recognized_reason=$text.Contains('请补充或核对');visible_submission_text=$text.Contains('提交审核')})
  $bitmap.Dispose();$stream.Dispose()
 }catch{$rows+=@([pscustomobject]@{screenshot=$f;error=$_.Exception.Message})}
}
[IO.File]::WriteAllText($OutputFile,(ConvertTo-Json -Depth 6 -InputObject $rows),[Text.UTF8Encoding]::new($false))
