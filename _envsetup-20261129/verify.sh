#!/bin/bash
echo "=== health ==="
curl -s -o /dev/null -w 'health=%{http_code}\n' --max-time 5 http://127.0.0.1:6017/health
echo "=== models ==="
curl -s --max-time 5 http://127.0.0.1:6017/v1/models
echo
echo "=== server proc ==="
pgrep -af "vllm.entrypoints.openai.api_server" | head -3
echo "=== cmdline flags ==="
PID=$(ss -ltnp 2>/dev/null | grep ':6017' | grep -o 'pid=[0-9]*' | head -1 | cut -d= -f2)
echo "listen_pid=$PID"
if [ -n "$PID" ]; then tr '\0' ' ' < /proc/$PID/cmdline; echo; fi
echo "=== log: version + kernel + kv pool ==="
grep -m3 -E "Initializing a V1 LLM engine|vLLM API server version|Starting vLLM" /root/autodl-tmp/logs/moe_49983.log | tail -3
grep -m2 -E "FLASH_ATTN|FlashAttention version" /root/autodl-tmp/logs/moe_49983.log
grep -m2 -E "Marlin|MarlinLinearKernel" /root/autodl-tmp/logs/moe_49983.log
grep -m1 -E "GPU KV cache size|Available KV cache memory" /root/autodl-tmp/logs/moe_49983.log
grep -m1 -E "Maximum concurrency for" /root/autodl-tmp/logs/moe_49983.log
grep -m2 -E "FlashInfer|sampling" /root/autodl-tmp/logs/moe_49983.log | tail -2
grep -m1 -E "init engine" /root/autodl-tmp/logs/moe_49983.log
echo "=== errors in log ==="
grep -c -iE "error|traceback|out of memory|oom" /root/autodl-tmp/logs/moe_49983.log
echo "=== gpu ==="
nvidia-smi --query-gpu=memory.used,memory.total,utilization.gpu --format=csv,noheader
echo "=== DONE ==="
