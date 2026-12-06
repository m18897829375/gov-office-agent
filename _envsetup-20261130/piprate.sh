#!/bin/bash
# piprate.sh - measure the torch wheel download rate through pip's temp/cache
echo "=== pip temp dirs ==="
du -sh /tmp/pip-* 2>/dev/null | tail -5
echo "=== watch 30s ==="
a=$(du -sb /tmp 2>/dev/null | cut -f1)
sleep 30
b=$(du -sb /tmp 2>/dev/null | cut -f1)
echo "/tmp delta over 30s = $(( (b-a)/1024 )) KB  (~$(( (b-a)/30/1024 )) KB/s)"
echo
echo "=== direct throughput probes ==="
for u in "https://download.pytorch.org/whl/cu130/nvidia_cudnn_cu13-9.20.0.48-py3-none-manylinux_2_27_x86_64.whl" \
         "https://mirrors.aliyun.com/pypi/simple/vllm/" ; do
  echo -n "$(echo $u | cut -c1-60)... "
  curl -sL -o /dev/null --max-time 8 -r 0-200000000 -w 'code=%{http_code} speed=%{speed_download}B/s got=%{size_download}\n' "$u" || echo FAIL
done
echo
echo "=== last pip line ==="
tail -c 600 /root/autodl-tmp/logs/chain.log | tr '\r' '\n' | tail -4
