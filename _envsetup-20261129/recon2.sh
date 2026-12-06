#!/bin/bash
echo "=== start_moe.sh ==="
cat /root/autodl-tmp/scripts/start_moe.sh
echo "=== md5 ==="
md5sum /root/autodl-tmp/scripts/start_moe.sh
echo "=== conda python pkgs ==="
/root/miniconda3/bin/python - <<'PY'
import importlib.metadata as md
for p in ["vllm","torch","transformers","triton","flashinfer-python","compressed-tensors","numpy"]:
    try:
        print(f"{p}=={md.version(p)}")
    except Exception as e:
        print(f"{p}: MISSING ({e.__class__.__name__})")
import torch, sys
print("python", sys.version.split()[0])
print("torch.cuda.is_available", torch.cuda.is_available())
print("torch.version.cuda", torch.version.cuda)
if torch.cuda.is_available():
    print("device", torch.cuda.get_device_name(0), torch.cuda.get_device_capability(0))
PY
echo "=== moe log tail ==="
tail -n 25 /root/autodl-tmp/logs/moe_49983.log
echo "=== boot log tail ==="
tail -n 15 /root/autodl-tmp/logs/start_moe_boot.log
echo "=== pid files ==="
for f in /root/autodl-tmp/moe_49983.pid /root/autodl-tmp/vllm_49983.pid; do echo "-- $f: $(cat $f 2>/dev/null)"; done
echo "=== DONE ==="
