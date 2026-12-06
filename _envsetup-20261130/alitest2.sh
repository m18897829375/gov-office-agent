#!/bin/bash
# alitest2.sh - proper absolute-URL throughput test on aliyun for the exact cudnn wheel
PY=/root/miniconda3/envs/vllm/bin/python
$PY - <<'PYEOF' > /tmp/aliuris.txt
import re, urllib.request
for pkg, ver in (("nvidia-cudnn-cu13", "9.20.0.48"), ("nvidia-cublas-cu13", None)):
    try:
        html = urllib.request.urlopen("https://mirrors.aliyun.com/pypi/simple/%s/" % pkg, timeout=40).read().decode("utf-8", "replace")
        urls = [u for u in re.findall(r'href="([^"]+)"', html) if "manylinux" in u and "x86_64" in u]
        pick = [u for u in urls if (ver and ver in u)] or urls[-1:]
        for u in pick:
            u = u.split("#")[0]
            if u.startswith("../"):
                u = "https://mirrors.aliyun.com/pypi/" + u[3:]
            print(u)
    except Exception as e:
        print("ERR", pkg, e)
PYEOF
cat /tmp/aliuris.txt
echo "=== 8 s probes ==="
while read -r u; do
  [ -z "$u" ] && continue
  echo -n "$(basename "$u" | cut -c1-55) -> "
  curl -sL -o /dev/null --max-time 8 -r 0-400000000 -w 'code=%{http_code} speed=%{speed_download}B/s got=%{size_download}\n' "$u" || echo FAIL
done < /tmp/aliuris.txt
echo
echo "=== current pip progress ==="
tail -c 400 /root/autodl-tmp/logs/chain.log | tr '\r' '\n' | tail -3
du -sh /tmp/pip-unpack-* 2>/dev/null | tail -3
