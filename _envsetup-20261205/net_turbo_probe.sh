#!/bin/bash
echo "=== stop any in-flight installer (single writer rule) ==="
for p in $(ps -eo pid,args | grep -E '[p]ip install|[u]v pip install' | awk '{print $1}'); do
  kill -9 "$p" 2>/dev/null && echo "killed $p"
done
sleep 2
ps -eo pid,args | grep -E '[p]ip install|[u]v pip install' || echo "CLEAN"
echo
echo "=== network_turbo available? ==="
ls -l /etc/network_turbo 2>/dev/null || echo "NO /etc/network_turbo"
echo
echo "=== baseline throughput (no proxy) ==="
curl -s -o /dev/null -m 12 -w 'pypi_org code=%{http_code} speed=%{speed_download}B/s got=%{size_download}\n' https://pypi.org/simple/torch/ || echo pypi_org TIMEOUT
curl -s -o /dev/null -m 12 -w 'pytorch_org code=%{http_code} speed=%{speed_download}B/s got=%{size_download}\n' https://download.pytorch.org/whl/cu130/torch/ || echo pytorch TIMEOUT
echo
echo "=== with network_turbo ==="
if [ -f /etc/network_turbo ]; then
  . /etc/network_turbo
  echo "http_proxy=$http_proxy https_proxy=$https_proxy"
  curl -s -o /dev/null -m 12 -w 'pypi_org_turbo code=%{http_code} speed=%{speed_download}B/s got=%{size_download}\n' https://pypi.org/simple/torch/ || echo pypi_org_turbo TIMEOUT
  curl -s -o /dev/null -m 12 -w 'pytorch_turbo code=%{http_code} speed=%{speed_download}B/s got=%{size_download}\n' https://download.pytorch.org/whl/cu130/torch/ || echo pytorch_turbo TIMEOUT
fi
echo "=== DONE ==="
