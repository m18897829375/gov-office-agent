#!/bin/bash
echo "=== pip log growth over 45s ==="
a=$(stat -c%s /root/autodl-tmp/logs/pip_install.log 2>/dev/null || echo 0)
sleep 45
b=$(stat -c%s /root/autodl-tmp/logs/pip_install.log 2>/dev/null || echo 0)
echo "delta=$((b-a)) bytes / 45s"
tail -2 /root/autodl-tmp/logs/pip_install.log
echo
echo "=== processes ==="
ps -eo pid,etime,args | grep -E '[p]ip install|[u]v pip' | head -3
echo
echo "=== mirror reachability (10s cap each) ==="
for u in https://download.pytorch.org/whl/cu130/ https://mirrors.aliyun.com/pypi/simple/ https://pypi.tuna.tsinghua.edu.cn/simple/ https://pypi.org/simple/; do
  printf '%s ' "$u"
  curl -s -o /dev/null -m 10 -w 'code=%{http_code} t=%{time_total}\n' "$u" || echo TIMEOUT
done
echo
echo "=== wheel throughput probe (torch cu130 index page) ==="
for u in https://download.pytorch.org/whl/cu130/torch/ https://mirrors.aliyun.com/pypi/simple/torch/; do
  printf '%s ' "$u"
  curl -s -o /dev/null -m 12 -w 'code=%{http_code} speed=%{speed_download}B/s got=%{size_download}\n' "$u" || echo TIMEOUT
done
echo "=== env size ==="
du -sh /root/miniconda3/envs/vllm 2>/dev/null
echo "=== DONE ==="
