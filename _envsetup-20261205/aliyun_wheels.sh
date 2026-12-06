#!/bin/bash
echo "=== aliyun pytorch-wheels index (http) ==="
curl -s -m 25 http://mirrors.aliyun.com/pytorch-wheels/cu130/ | head -40
echo
echo "=== torch wheel filename (cp312) ==="
curl -s -m 25 http://mirrors.aliyun.com/pytorch-wheels/cu130/torch/ | grep -oE 'torch-2\.13\.0[^"<>]*cp312[^"<>]*\.whl' | head -5
echo
echo "=== vllm wheel filename via aliyun pypi index ==="
curl -s -m 25 http://mirrors.aliyun.com/pypi/simple/vllm/ | grep -oE 'vllm-0\.31\.0[^"<>]*\.whl' | head -3
echo
echo "=== raw range test (aliyun pytorch-wheels) ==="
U=$(curl -s -m 20 http://mirrors.aliyun.com/pytorch-wheels/cu130/torch/ | grep -oE 'https?://[^"]*torch-2\.13\.0[^"]*cp312[^"]*\.whl' | head -1)
echo "url=$U"
if [ -n "$U" ]; then
  curl -s -o /dev/null -m 20 -r 0-30000000 -w 'range30MB code=%{http_code} speed=%{speed_download}B/s got=%{size_download}\n' "$U"
fi
echo "=== DONE ==="
