#!/bin/bash
# install_env.sh  - WP0 step 2: python 3.12 + vllm 0.31.0 + torch 2.13.0+cu130 + transformers 5.17.0
# runs detached; progress goes to /root/autodl-tmp/logs/install_env.log
exec 2>&1
export PATH=/root/miniconda3/bin:$PATH
set -x
ts() { date -Is; }
echo "=== START $(ts) ==="

echo "--- stage 1: conda create -n vllm python=3.12 (idempotent, retrying) ---"
bash /root/autodl-tmp/conda_bootstrap.sh || { echo "STAGE1_FAIL"; exit 11; }
echo "=== STAGE1_DONE $(ts) ==="

source /root/miniconda3/etc/profile.d/conda.sh
conda activate vllm
which python
python -V
python -m pip -V
python -m pip install --upgrade pip setuptools wheel || echo "PIP_UPGRADE_WARN"

echo "--- stage 2: torch 2.13.0+cu130 from pytorch cu130 index (aliyun as extra for deps) ---"
python -m pip install "torch==2.13.0+cu130" \
  --index-url https://download.pytorch.org/whl/cu130 \
  --extra-index-url http://mirrors.aliyun.com/pypi/simple \
  --trusted-host mirrors.aliyun.com --trusted-host download.pytorch.org
RC2=$?
echo "=== STAGE2 rc=$RC2 $(ts) ==="
if [ $RC2 -ne 0 ]; then echo "STAGE2_FAIL"; exit 12; fi

echo "--- stage 3: vllm==0.31.0 + transformers==5.17.0 (aliyun mirror) ---"
python -m pip install "vllm==0.31.0" "transformers==5.17.0" || { echo "STAGE3_FAIL"; exit 13; }
echo "=== STAGE3_DONE $(ts) ==="

echo "--- stage 4: enforce exact versions ---"
python - <<'EOF'
import importlib, sys
for m in ("torch","vllm","transformers"):
    try:
        mod = importlib.import_module(m)
        print(f"{m}=={getattr(mod,'__version__','?')}")
    except Exception as e:
        print(f"{m} IMPORT_FAIL {type(e).__name__}: {e}")
EOF

echo "--- stage 5: torch cuda probe ---"
python -c "import torch;print('torch',torch.__version__);print('cuda_available',torch.cuda.is_available());print('torch_cuda',torch.version.cuda);print('device_count',torch.cuda.device_count());print('device',torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'n/a')"

echo "--- stage 6: pip freeze ---"
python -m pip freeze > /root/autodl-tmp/logs/pip-freeze.txt
wc -l /root/autodl-tmp/logs/pip-freeze.txt
echo "=== ALL_DONE $(ts) ==="
