#!/bin/bash
# alitest.sh - is aliyun's PyPI mirror faster than download.pytorch.org for the nvidia-*cu13 wheels?
PKG=nvidia-cudnn-cu13
echo "=== resolve $PKG on aliyun ==="
URL=$(/root/miniconda3/envs/vllm/bin/python - "$PKG" <<'PYEOF'
import re, sys, urllib.request
pkg = sys.argv[1]
html = urllib.request.urlopen("https://mirrors.aliyun.com/pypi/simple/%s/" % pkg, timeout=40).read().decode("utf-8", "replace")
urls = re.findall(r'href="([^"]+)"', html)
cand = [u for u in urls if "manylinux" in u and "x86_64" in u]
print(cand[-1] if cand else "")
PYEOF
)
echo "url=$URL"
if [ -n "$URL" ]; then
  echo "=== 8 s range probe ==="
  curl -sL -o /dev/null --max-time 8 -r 0-400000000 \
    -w 'code=%{http_code} speed=%{speed_download}B/s got=%{size_download}\n' "$URL"
fi
echo
echo "=== compare: same package on download.pytorch.org ==="
/root/miniconda3/envs/vllm/bin/python - <<'PYEOF'
import re, urllib.request
try:
    html = urllib.request.urlopen("https://download.pytorch.org/whl/cu130/nvidia-cudnn-cu13/", timeout=40).read().decode()
    urls = [u for u in re.findall(r'href="([^"]+)"', html) if "manylinux" in u]
    print(urls[-1] if urls else "none")
except Exception as e:
    print("ERR", e)
PYEOF
