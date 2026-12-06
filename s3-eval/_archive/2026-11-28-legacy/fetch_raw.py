import urllib.request, pathlib
url = "https://www.gov.cn/xinwen/2022zccfh/25/wzsl.htm"
req = urllib.request.Request(url, headers={"User-Agent":"Mozilla/5.0"})
raw = urllib.request.urlopen(req, timeout=30).read()
p = pathlib.Path(r"C:\Users\ASUS\Desktop\agent开发项目\s3-eval\raw.html")
p.write_bytes(raw)
print("bytes", len(raw))
