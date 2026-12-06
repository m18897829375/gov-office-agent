#!/bin/bash
echo "=== uptime of engine ==="
ps -o pid,lstart,etime,cmd -p $(cat /root/autodl-tmp/moe_49983.pid) | cut -c1-140
echo "=== health/models ==="
curl -s -o /dev/null -w 'health=%{http_code} ' http://127.0.0.1:6017/health
curl -s http://127.0.0.1:6017/v1/models | head -c 160; echo
echo "=== ready timeline ==="
grep -E "Starting vLLM server|init engine took|GPU KV cache size" /root/autodl-tmp/logs/moe_49983.log | tail -3
echo "=== listening ==="
ss -ltnp 2>/dev/null | grep 6017
echo "=== gpu/disk ==="
nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader
df -h /root/autodl-tmp | tail -1
echo "=== DONE ==="
