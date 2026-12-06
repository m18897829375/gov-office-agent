#!/bin/bash
echo "=== integrity ==="
find /root/autodl-tmp/models/Qwen3-30B-A3B-2507-AWQ -type f -printf '%s\n' | awk '{s+=$1;n++} END {printf "model_files=%d bytes=%.0f\n", n, s}'
/root/miniconda3/envs/vllm/bin/python -c "import json;print('index_total_size', json.load(open('/root/autodl-tmp/models/Qwen3-30B-A3B-2507-AWQ/model.safetensors.index.json'))['metadata']['total_size'])"
md5sum /root/autodl-tmp/scripts/start_moe.sh
/root/miniconda3/envs/vllm/bin/python -c "import torch,vllm,transformers;print('torch',torch.__version__,'cuda',torch.version.cuda,'vllm',vllm.__version__,'tf',transformers.__version__,'devices',torch.cuda.device_count())"
df -h /root/autodl-tmp | tail -1

echo "=== start engine ==="
if pgrep -f "vllm.entrypoints" > /dev/null; then
  echo "ALREADY_RUNNING pid=$(pgrep -f 'vllm.entrypoints' | head -1)"
else
  cd /root/autodl-tmp || exit 1
  setsid nohup bash /root/autodl-tmp/scripts/start_moe.sh > /root/autodl-tmp/logs/start_moe_20261206.log 2>&1 < /dev/null &
  echo "LAUNCHED pid=$!"
fi
for i in $(seq 1 60); do
  C=$(curl -s -o /dev/null -w '%{http_code}' --max-time 2 http://127.0.0.1:6017/health || true)
  [ "$C" = "200" ] && { echo "READY after $((i*5))s"; break; }
  sleep 5
done
curl -s -o /dev/null -w 'final_health=%{http_code}\n' --max-time 5 http://127.0.0.1:6017/health
PID=$(pgrep -f "vllm.entrypoints" | head -1); echo "pid=$PID"
tr '\0' ' ' < /proc/$PID/cmdline | head -c 600; echo
echo "=== engine markers ==="
LOG=/root/autodl-tmp/logs/moe_6017.log
grep -m1 -E "Initializing a V1 LLM engine" "$LOG" | cut -c1-80
for pat in "Using FLASH_ATTN" "FlashAttention version" "MarlinLinearKernel for CompressedTensorsWNA16" "FlashInfer for top-p" "GPU KV cache size" "init engine"; do
  grep -m1 -E "$pat" "$LOG"
done
echo "errors_in_log=$(grep -ciE 'error|traceback|out of memory|oom' "$LOG")"
nvidia-smi --query-gpu=memory.used,memory.total,utilization.gpu --format=csv,noheader
echo "=== DONE ==="
