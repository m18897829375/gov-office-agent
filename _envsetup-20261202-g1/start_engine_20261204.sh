#!/bin/bash
echo "=== model bytes (correct 64-bit sum) ==="
find /root/autodl-tmp/models/Qwen3-30B-A3B-2507-AWQ -type f -printf '%s\n' | awk '{s+=$1;n++} END {printf "files=%d bytes=%.0f\n", n, s}'
/root/miniconda3/envs/vllm/bin/python - <<'PY'
import importlib.metadata as md
for p in ("flashinfer-python","compressed-tensors","numpy","transformers","vllm","torch"):
    try: print(p, md.version(p))
    except Exception: print(p, "MISSING")
PY
echo "=== start engine ==="
if pgrep -f "vllm.entrypoints" > /dev/null; then
  echo "ALREADY_RUNNING pid=$(pgrep -f 'vllm.entrypoints' | head -1)"
else
  cd /root/autodl-tmp || exit 1
  setsid nohup bash /root/autodl-tmp/scripts/start_moe.sh > /root/autodl-tmp/logs/start_moe_20261204.log 2>&1 < /dev/null &
  echo "LAUNCHED pid=$!"
fi
echo "=== waiting for health (max 300s) ==="
for i in $(seq 1 60); do
  C=$(curl -s -o /dev/null -w '%{http_code}' --max-time 2 http://127.0.0.1:6017/health || true)
  if [ "$C" = "200" ]; then echo "READY after ${i}x5s"; break; fi
  sleep 5
done
curl -s -o /dev/null -w 'final_health=%{http_code}\n' --max-time 5 http://127.0.0.1:6017/health
curl -s --max-time 5 http://127.0.0.1:6017/v1/models | head -c 160; echo
echo "=== proc ==="
PID=$(pgrep -f "vllm.entrypoints" | head -1); echo "pid=$PID"
tr '\0' ' ' < /proc/$PID/cmdline 2>/dev/null; echo
echo "=== log key lines ==="
grep -m1 -E "Initializing a V1 LLM engine" /root/autodl-tmp/logs/moe_6017.log
grep -m1 -E "Using FLASH_ATTN" /root/autodl-tmp/logs/moe_6017.log
grep -m1 -E "FlashAttention version" /root/autodl-tmp/logs/moe_6017.log
grep -m1 -E "MarlinLinearKernel for CompressedTensorsWNA16" /root/autodl-tmp/logs/moe_6017.log
grep -m1 -E "FlashInfer for top-p" /root/autodl-tmp/logs/moe_6017.log
grep -m1 -E "GPU KV cache size" /root/autodl-tmp/logs/moe_6017.log
echo "=== DONE ==="
