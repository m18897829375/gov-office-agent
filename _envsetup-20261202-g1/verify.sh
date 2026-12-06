#!/bin/bash
echo "=== health/models ==="
curl -s -o /dev/null -w 'health=%{http_code}\n' --max-time 5 http://127.0.0.1:6017/health
curl -s --max-time 5 http://127.0.0.1:6017/v1/models | head -c 200; echo
echo "=== cmdline (expect 14 flags incl priority) ==="
PID=$(pgrep -f "vllm.entrypoints.openai.api_server" | head -1)
echo "pid=$PID"
tr '\0' ' ' < /proc/$PID/cmdline; echo
for f in --scheduling-policy --max-num-seqs --max-num-batched-tokens --max-model-len --gpu-memory-utilization --tool-call-parser; do
  printf '%s=%s ' "$f" "$(tr '\0' '\n' < /proc/$PID/cmdline | grep -A1 -x "$f" | tail -1)"
done; echo
tr '\0' '\n' < /proc/$PID/cmdline | grep -q -- '--enforce-eager' && echo "BAD: enforce-eager present" || echo "ok: no enforce-eager"
echo "=== kernel / KV (log) ==="
LOG=$(ls -t /root/autodl-tmp/logs/moe_6017.log 2>/dev/null | head -1); echo "log=$LOG"
grep -m1 -E "Initializing a V1 LLM engine" "$LOG" | cut -c1-90
grep -m1 -E "Using FLASH_ATTN" "$LOG"
grep -m1 -E "FlashAttention version" "$LOG"
grep -m1 -E "MarlinLinearKernel for CompressedTensorsWNA16" "$LOG"
grep -m1 -E "FlashInfer for top-p" "$LOG"
grep -m1 -E "GPU KV cache size" "$LOG"
grep -m1 -E "init engine" "$LOG"
echo "=== log errors ==="
grep -ciE "error|traceback|out of memory|oom" "$LOG"
echo "=== model bytes ==="
find /root/autodl-tmp/models/Qwen3-30B-A3B-2507-AWQ -type f -printf '%s\n' | awk '{s+=$1; n++} END {print "files="n" bytes="s}'
python3 -c "import json;print('index_total_size', json.load(open('/root/autodl-tmp/models/Qwen3-30B-A3B-2507-AWQ/model.safetensors.index.json'))['metadata']['total_size'])" 2>/dev/null || /root/miniconda3/bin/python -c "import json;print('index_total_size', json.load(open('/root/autodl-tmp/models/Qwen3-30B-A3B-2507-AWQ/model.safetensors.index.json'))['metadata']['total_size'])"
echo "=== gpu ==="
nvidia-smi --query-gpu=index,memory.used,memory.total,utilization.gpu,temperature.gpu,power.draw --format=csv,noheader
echo "=== disk ==="
df -h /root/autodl-tmp | tail -1
echo "=== DONE ==="
