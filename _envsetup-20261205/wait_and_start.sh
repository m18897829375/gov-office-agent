#!/bin/bash
# wait_and_start.sh - wait for the pip install to finish (torch+vllm importable), then start vLLM.
LOG=/root/autodl-tmp/logs/wait_and_start.log
PY=/root/miniconda3/envs/vllm/bin/python
{
echo "=== wait_and_start start $(date -Is) ==="
for i in $(seq 1 240); do
  if "$PY" -c "import torch, vllm, transformers" 2>/dev/null; then
    echo "IMPORTABLE after $((i*15))s $(date -Is)"
    break
  fi
  if ! pgrep -f '[p]ip install' > /dev/null && [ $i -gt 8 ]; then
    echo "no pip process and still not importable -> giving up after $((i*15))s"
    "$PY" -c "import torch" 2>&1 | tail -2
    exit 2
  fi
  sleep 15
done
"$PY" - <<'PY'
import importlib.metadata as md, torch
for p in ("torch","vllm","transformers","triton","flashinfer-python","compressed-tensors"):
    try: print(p, md.version(p))
    except Exception: print(p, "MISSING")
print("cuda_available", torch.cuda.is_available(), "torch_cuda", torch.version.cuda, "devices", torch.cuda.device_count())
PY
echo "=== start engine $(date -Is) ==="
cd /root/autodl-tmp || exit 1
if pgrep -f "vllm.entrypoints" > /dev/null; then echo "ENGINE_ALREADY_RUNNING"; else
  setsid nohup bash /root/autodl-tmp/scripts/start_moe.sh > /root/autodl-tmp/logs/start_moe_20261205.log 2>&1 < /dev/null &
  echo "ENGINE_LAUNCHED pid=$!"
fi
for i in $(seq 1 60); do
  C=$(curl -s -o /dev/null -w '%{http_code}' --max-time 2 http://127.0.0.1:6017/health || true)
  [ "$C" = "200" ] && { echo "READY after $((i*5))s $(date -Is)"; break; }
  sleep 5
done
curl -s -o /dev/null -w 'final_health=%{http_code}\n' --max-time 5 http://127.0.0.1:6017/health
echo "=== done $(date -Is) ==="
} >> "$LOG" 2>&1
