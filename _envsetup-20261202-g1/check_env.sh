#!/bin/bash
echo "=== conda env ==="
/root/miniconda3/envs/vllm/bin/python -V 2>&1
/root/miniconda3/envs/vllm/bin/python - <<'PY' 2>&1
import importlib, torch
for m in ("vllm","torch","transformers","triton","flashinfer_json"):
    try:
        mod = importlib.import_module(m); print(m, getattr(mod,"__version__","?"))
    except Exception as e:
        print(m, "MISSING", type(e).__name__)
print("cuda_available", torch.cuda.is_available(), "torch_cuda", torch.version.cuda, "devices", torch.cuda.device_count())
PY
echo "=== model ==="
find /root/autodl-tmp/models/Qwen3-30B-A3B-2507-AWQ -type f -printf '%s\n' | awk '{s+=$1;n++} END {printf "files=%d bytes=%d\n", n, s}'
/root/miniconda3/envs/vllm/bin/python -c "import json;print('index_total_size', json.load(open('/root/autodl-tmp/models/Qwen3-30B-A3B-2507-AWQ/model.safetensors.index.json'))['metadata']['total_size'])"
echo "=== start script ==="
md5sum /root/autodl-tmp/scripts/start_moe.sh; stat -c 'size=%s' /root/autodl-tmp/scripts/start_moe.sh
echo "=== engine / ports ==="
pgrep -af "vllm.entrypoints" || echo "no vllm process"
(ss -ltn 2>/dev/null | grep -E ':6017|:6020') || echo "6017/6020 not listening"
echo "=== last engine log tail ==="
ls -l /root/autodl-tmp/logs/moe_6017.log 2>/dev/null && tail -3 /root/autodl-tmp/logs/moe_6017.log
echo "=== disk / mem ==="
df -h /root/autodl-tmp | tail -1
free -g | head -2
echo "=== DONE ==="
