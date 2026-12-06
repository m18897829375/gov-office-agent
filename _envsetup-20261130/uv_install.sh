#!/bin/bash
# uv_install.sh - install the stack with uv instead of pip.
# pip 26 downloads with ONE connection: measured 1.29 MB/s from the aliyun mirror on this
# container, i.e. ~50 min for the ~4 GB torch cu130 dependency closure. uv fetches
# concurrently (default 16 connections), which is the only lever that matters here -- the
# container sustains ~11 MB/s aggregate (the 18 GB model came down in 26 min that way).
set -u
export PATH=/root/miniconda3/envs/vllm/bin:$PATH
LOG=/root/autodl-tmp/logs/uv_install.log
{
echo "=== START $(date -Is) ==="
echo "--- install uv into base python ---"
/root/miniconda3/bin/python3 -m pip install -q --upgrade uv 2>&1 | tail -3
/root/miniconda3/bin/uv --version || { echo "UV_INSTALL_FAIL"; exit 20; }

export UV_INDEX_URL=http://mirrors.aliyun.com/pypi/simple
export UV_EXTRA_INDEX_URL=https://download.pytorch.org/whl/cu130
export UV_INSECURE_HOST=mirrors.aliyun.com
export UV_HTTP_TIMEOUT=180
export UV_CONCURRENT_DOWNLOADS=24

echo "--- uv pip install torch==2.13.0+cu130 ---"
/root/miniconda3/bin/uv pip install --python /root/miniconda3/envs/vllm/bin/python \
  --index-strategy unsafe-best-match \
  "torch==2.13.0+cu130"
echo "TORCH_RC=$?"

echo "--- uv pip install vllm==0.31.0 transformers==5.17.0 ---"
/root/miniconda3/bin/uv pip install --python /root/miniconda3/envs/vllm/bin/python \
  --index-strategy unsafe-best-match \
  "vllm==0.31.0" "transformers==5.17.0"
echo "VLLM_RC=$?"

echo "--- versions ---"
/root/miniconda3/envs/vllm/bin/python - <<'EOF'
import importlib
for m in ("torch","vllm","transformers"):
    try:
        mod=importlib.import_module(m); print(m, getattr(mod,"__version__","?"))
    except Exception as e:
        print(m,"IMPORT_FAIL",type(e).__name__,e)
import torch
print("cuda_available", torch.cuda.is_available(), "torch_cuda", torch.version.cuda)
EOF
echo "--- pip freeze ---"
/root/miniconda3/envs/vllm/bin/python -m pip freeze > /root/autodl-tmp/logs/pip-freeze.txt
wc -l /root/autodl-tmp/logs/pip-freeze.txt
echo "=== DONE $(date -Is) ==="
} > "$LOG" 2>&1
echo "uv_install finished"
tail -25 "$LOG"
