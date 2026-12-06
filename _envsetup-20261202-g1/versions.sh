#!/bin/bash
# versions.sh - WP0 step 2 evidence: exact versions + CUDA availability + nvidia-smi
VENV=/root/miniconda3/envs/vllm
export PATH=$VENV/bin:$PATH
echo "=== date / host ==="
date -Is; hostname
echo
echo "=== python ==="
$VENV/bin/python -V
$VENV/bin/python -c 'import sys;print("executable", sys.executable)'
echo
echo "=== pip freeze (key packages) ==="
$VENV/bin/python -m pip freeze | grep -iE '^(vllm|torch|transformers|triton|flashinfer|compressed|humming|numpy|xformers|tokenizers|safetensors|pillow|nvidia|ray|outlines|lm-format)' | sort
echo
echo "=== import probe ==="
$VENV/bin/python - <<'PYEOF'
import importlib
for m in ("torch", "vllm", "transformers", "triton", "flashinfer", "compressed_tensors", "xformers"):
    try:
        mod = importlib.import_module(m)
        print("%-20s %s" % (m, getattr(mod, "__version__", "?")))
    except Exception as e:
        print("%-20s IMPORT_FAIL %s: %s" % (m, type(e).__name__, e))
import torch
print("torch.cuda.is_available =", torch.cuda.is_available())
print("torch.version.cuda     =", torch.version.cuda)
print("torch.version.git      =", torch.version.git_version[:12] if torch.version.git_version else None)
print("device_count           =", torch.cuda.device_count())
if torch.cuda.is_available():
    p = torch.cuda.get_device_properties(0)
    print("device_name            =", torch.cuda.get_device_name(0))
    print("capability             =", torch.cuda.get_device_capability(0))
    print("total_memory_MiB       =", p.total_memory // (1024*1024))
import vllm
print("vllm.__version__       =", vllm.__version__)
from transformers import AutoConfig
print("transformers           =", __import__("transformers").__version__)
PYEOF
echo
echo "=== nvidia-smi ==="
nvidia-smi
echo
echo "=== host nvcc ==="
/usr/local/cuda/bin/nvcc --version 2>/dev/null | tail -2
ls -d /usr/local/cuda* 2>/dev/null
echo
echo "=== venv cu13 nvcc (if any) ==="
SP=$($VENV/bin/python -c 'import site;print(site.getsitepackages()[0])')
ls -d "$SP"/nvidia/* 2>/dev/null | head -20
find "$SP/nvidia" -maxdepth 3 -name nvcc -type f 2>/dev/null | head -3
echo
echo "=== disk ==="
df -h / /root/autodl-tmp
