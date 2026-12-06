#!/bin/bash
# throughput.sh - measure achievable aggregate download throughput from ModelScope
REPO=cyankiwi/Qwen3-30B-A3B-Instruct-2507-AWQ-4bit
URL="https://www.modelscope.cn/models/$REPO/resolve/master/model-00002-of-00004.safetensors"
echo "=== 1 conn, 10 s ==="
curl -sL -o /dev/null --max-time 10 -r 0-200000000 -w 'speed=%{speed_download} B/s code=%{http_code}\n' "$URL"
echo "=== 8 parallel conns, 10 s each ==="
for i in $(seq 0 7); do
  off=$((i * 300000000))
  curl -sL -o /dev/null --max-time 10 -r ${off}-$((off+200000000)) \
    -w "conn$i speed=%{speed_download} code=%{http_code}\n" "$URL" &
done
wait
echo "=== done ==="
