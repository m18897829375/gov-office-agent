#!/bin/bash
# pip_install2.sh - install with ALIYUN as the primary index (fast, and it mirrors the
# nvidia-*-cu13 wheels) and download.pytorch.org only as the extra index, which is
# needed solely for the `+cu130` local version of torch itself.
# Rationale: pip's single-connection downloads from pypi.nvidia.com (where
# download.pytorch.org redirects) crawl at tens of KB/s from this container, while the
# aliyun mirror sustains several MB/s.
set -u
export PATH=/root/miniconda3/envs/vllm/bin:$PATH
LOG=/root/autodl-tmp/logs/install_env2.log
{
echo "=== START $(date -Is) ==="
python -V
python -m pip install --upgrade pip setuptools wheel 2>&1 | tail -2
echo "--- torch (pytorch index, aliyun for deps) ---"
python -m pip install "torch==2.13.0+cu130" \
  --extra-index-url https://download.pytorch.org/whl/cu130 \
  --index-url http://mirrors.aliyun.com/pypi/simple \
  --trusted-host mirrors.aliyun.com --trusted-host download.pytorch.org
echo "TORCH_RC=$?"
echo "--- vllm + transformers (aliyun) ---"
python -m pip install "vllm==0.31.0" "transformers==5.17.0" \
  --index-url http://mirrors.aliyun.com/pypi/simple \
  --trusted-host mirrors.aliyun.com
echo "VLLM_RC=$?"
echo "--- versions ---"
python - <<'EOF'
import importlib
for m in ("torch","vllm","transformers"):
    try:
        mod=importlib.import_module(m); print(m, getattr(mod,"__version__","?"))
    except Exception as e:
        print(m,"IMPORT_FAIL",type(e).__name__,e)
import torch
print("cuda_available", torch.cuda.is_available(), "torch_cuda", torch.version.cuda)
EOF
echo "=== DONE $(date -Is) ==="
} > "$LOG" 2>&1
echo "pip_install2 finished rc=$?"
tail -20 "$LOG"
