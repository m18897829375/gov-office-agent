#!/bin/bash
# install_21641.sh - torch from SJTU pytorch-wheels mirror (1.2 MB/s), deps + vllm from aliyun pypi.
# Single writer: this script is the only installer allowed to touch envs/vllm.
set -u
LOG=/root/autodl-tmp/logs/install_20261205.log
PY=/root/miniconda3/envs/vllm/bin/python
SJTU=https://mirror.sjtu.edu.cn/pytorch-wheels/cu130
ALI=http://mirrors.aliyun.com/pypi/simple

echo "=== START $(date -Is) ===" > "$LOG"
"$PY" -V >> "$LOG" 2>&1

echo "--- stage 1: torch 2.13.0+cu130 (SJTU) ---" >> "$LOG"
"$PY" -m pip install --no-input --progress-bar off \
  --index-url "$SJTU" \
  --extra-index-url "$ALI" \
  --trusted-host mirrors.aliyun.com \
  "torch==2.13.0+cu130" >> "$LOG" 2>&1
echo "TORCH_RC=$?" >> "$LOG"

echo "--- stage 2: vllm 0.31.0 + transformers 5.17.0 (aliyun) ---" >> "$LOG"
"$PY" -m pip install --no-input --progress-bar off \
  --index-url "$ALI" \
  --trusted-host mirrors.aliyun.com \
  "vllm==0.31.0" "transformers==5.17.0" >> "$LOG" 2>&1
echo "VLLM_RC=$?" >> "$LOG"

echo "--- stage 3: verify ---" >> "$LOG"
"$PY" - <<'PY' >> "$LOG" 2>&1
import importlib.metadata as md
for p in ("torch","vllm","transformers","triton","flashinfer-python","compressed-tensors"):
    try: print(p, md.version(p))
    except Exception: print(p, "MISSING")
import torch
print("cuda_available", torch.cuda.is_available(), "torch_cuda", torch.version.cuda, "devices", torch.cuda.device_count())
PY
"$PY" -m pip check >> "$LOG" 2>&1
echo "=== DONE $(date -Is) ===" >> "$LOG"
