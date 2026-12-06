#!/bin/bash
# uv_once.sh - ONE installer, pytorch index first (only torch needs +cu130), aliyun as the
# fallback index for every other package. uv downloads concurrently, which is the whole
# point: this container gives ~1.3 MB/s per TCP connection but ~11 MB/s aggregate.
set -u
LOG=/root/autodl-tmp/logs/uv_once.log
export UV_INDEX_URL=https://download.pytorch.org/whl/cu130
export UV_EXTRA_INDEX_URL=http://mirrors.aliyun.com/pypi/simple
export UV_INSECURE_HOST=mirrors.aliyun.com
export UV_HTTP_TIMEOUT=240
export UV_CONCURRENT_DOWNLOADS=32
exec > "$LOG" 2>&1
echo "=== START $(date -Is) ==="
/root/miniconda3/bin/uv pip install --python /root/miniconda3/envs/vllm/bin/python \
  "torch==2.13.0+cu130"
echo "TORCH_RC=$?  $(date -Is)"
/root/miniconda3/envs/vllm/bin/python -c "import torch;print('torch',torch.__version__,'cuda',torch.version.cuda,'avail',torch.cuda.is_available())" || echo TORCH_IMPORT_FAIL
echo "=== TORCH STEP DONE $(date -Is) ==="
