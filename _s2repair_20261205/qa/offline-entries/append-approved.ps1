$ErrorActionPreference='Stop'
$path='C:/Users/ASUS/Desktop/workspace/tasks/experiment-log.md'
$utf=[Text.UTF8Encoding]::new($false,$true)
$stream=[IO.File]::Open($path,[IO.FileMode]::Open,[IO.FileAccess]::ReadWrite,[IO.FileShare]::Read)
try {
 $original=[byte[]]::new($stream.Length)
 $stream.ReadExactly($original)
 $old=$utf.GetString($original)
 $prefixHash=[Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($original))
 $matches=[regex]::Matches($old,'(?m)^#{1,6}\s+(?:\*\*)?E(\d+)(?=[：:、\s（(—-])')
 if($matches.Count -eq 0){throw 'No numbered experiment headings'}
 $id=[int](($matches|ForEach-Object {[int]$_.Groups[1].Value}|Measure-Object -Maximum).Maximum)
 $newline=if($old.Contains("`r`n")){"`r`n"}else{"`n"}
 $sections=@()
 $numbers=@()
 foreach($v in 'B','C','D'){
  $body=[IO.File]::ReadAllText((Join-Path $PSScriptRoot "$v-draft.md"),$utf).Trim()
  if(-not $body.StartsWith('### E{ID}：')){throw 'Invalid heading'}
  $name=($body -split '\r?\n')[0].Replace('### E{ID}：','')
  if($old.Contains($name)){throw "Already present $name"}
  $id++
  $numbers+=$id
  $sections+=($body.Replace('{ID}',[string]$id) -replace '\r?\n',$newline)
 }
 $tail=$newline+$newline+($sections -join ($newline+$newline))+$newline
 $bytes=$utf.GetBytes($tail)
 $stream.Position=$original.Length
 $stream.Write($bytes,0,$bytes.Length)
 $stream.Flush($true)
 $stream.Position=0
 $before=[byte[]]::new($original.Length)
 $stream.ReadExactly($before)
 $readtail=[byte[]]::new($bytes.Length)
 $stream.ReadExactly($readtail)
 if([Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($before)) -ne $prefixHash -or $utf.GetString($readtail) -cne $tail){throw 'Readback mismatch'}
 [pscustomobject]@{experiments=$numbers;original_bytes=$original.Length;prefix_sha256=$prefixHash;appended_bytes=$bytes.Length;final_bytes=$stream.Length;prefix_verified=$true;tail_verified=$true} |ConvertTo-Json
} finally {$stream.Dispose()}
