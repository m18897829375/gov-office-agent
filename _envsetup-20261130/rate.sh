#!/bin/bash
# rate.sh - measure the actual current download rate over a 30 s window
F=/root/autodl-tmp/models/Qwen3-30B-A3B-2507-AWQ
a=$(du -sb "$F" | cut -f1)
sleep 30
b=$(du -sb "$F" | cut -f1)
echo "apparent_a=$a apparent_b=$b delta=$((b-a)) bytes in 30s => $(( (b-a)/30/1024 )) KB/s"
echo "--- active connections ---"
ss -tnp 2>/dev/null | grep -c ':443' || true
echo "--- last log line ---"
grep -a 'MB/s' /root/autodl-tmp/logs/model_download.log | tail -1
echo "--- single-conn raw speed (5 s, shard 2) ---"
curl -sL -o /dev/null --max-time 5 -r 0-500000000 \
  -w 'code=%{http_code} speed=%{speed_download} B/s downloaded=%{size_download}\n' \
  "https://www.modelscope.cn/models/cyankiwi/Qwen3-30B-A3B-Instruct-2507-AWQ-4bit/resolve/master/model-00002-of-00004.safetensors"
