param(
  [Parameter(Mandatory=$true)][string]$Url,
  [string]$Mode = "links",     # links | text | both
  [string]$Filter = "content\.html|\.docx?$|\.pdf$|\.mp4|\.wmv|\.flv",
  [int]$Max = 40,
  [int]$TextChars = 3000
)
$ProgressPreference='SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor [Net.SecurityProtocolType]::Tls11 -bor [Net.SecurityProtocolType]::Tls
$hdr = @{ "User-Agent"="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"; "Accept-Language"="zh-CN,zh;q=0.9" }
try {
  $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 30 -Headers $hdr -MaximumRedirection 5
} catch {
  "FETCHERR: $($_.Exception.Message)"
  exit 1
}
$html = $resp.Content
if ($html -isnot [string]) { $html = [Text.Encoding]::UTF8.GetString($resp.RawContentStream.ToArray()) }
"=== HTTP $($resp.StatusCode) | bytes=$($html.Length) | final=$($resp.BaseResponse.ResponseUri) ==="

# try to fix encoding: many gov sites are utf-8; if lots of mojibake, re-decode
if ($html -match 'charset=["'']?(gb2312|gbk|GB2312|GBK)') {
  try {
    $bytes = $resp.RawContentStream.ToArray()
    $html = [Text.Encoding]::GetEncoding("GB18030").GetString($bytes)
    "=== re-decoded as GB18030 ==="
  } catch { }
}

if ($Mode -eq "links" -or $Mode -eq "both") {
  "--- LINKS (filter: $Filter) ---"
  $rx = [regex]'(?is)<a\s[^>]*href\s*=\s*["'']?([^"'' >]+)["'']?[^>]*>(.*?)</a>'
  $n = 0
  foreach ($m in $rx.Matches($html)) {
    $href = $m.Groups[1].Value
    if ($Filter -and $href -notmatch $Filter) { continue }
    $t = $m.Groups[2].Value -replace '(?s)<[^>]+>','' -replace '&nbsp;',' ' -replace '\s+',' '
    $t = $t.Trim()
    if ($t.Length -gt 90) { $t = $t.Substring(0,90) }
    "[$n] $t  ::  $href"
    $n++
    if ($n -ge $Max) { break }
  }
  if ($n -eq 0) { "(no links matched)" }
}

if ($Mode -eq "text" -or $Mode -eq "both") {
  "--- TEXT ---"
  $body = $html
  $body = [regex]::Replace($body,'(?is)<script.*?</script>',' ')
  $body = [regex]::Replace($body,'(?is)<style.*?</style>',' ')
  $body = [regex]::Replace($body,'(?is)<!--.*?-->',' ')
  $body = [regex]::Replace($body,'(?is)<br\s*/?>',"`n")
  $body = [regex]::Replace($body,'(?is)</(p|div|li|tr|h1|h2|h3|td)>',"`n")
  $body = [regex]::Replace($body,'(?s)<[^>]+>',' ')
  $body = $body -replace '&nbsp;',' ' -replace '&amp;','&' -replace '&lt;','<' -replace '&gt;','>' -replace '&quot;','"'
  $lines = $body -split "`n" | ForEach-Object { $_.Trim() -replace '\s{2,}',' ' } | Where-Object { $_.Length -gt 1 }
  $joined = ($lines -join "`n")
  if ($joined.Length -gt $TextChars) { $joined.Substring(0,$TextChars) + "`n...[TRUNCATED total=$($joined.Length)]" } else { $joined }
}
