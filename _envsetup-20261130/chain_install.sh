#!/bin/bash
# chain_install.sh v2
# Order of operations on a ~5-6 MB/s container egress:
#   1. model shards download in parallel (already running: fetch_ms.py + 3x fetch_one.py)
#   2. conda create runs alongside at low priority -- it is only ~60 MB and must not
#      block for an hour behind the model
#   3. once BOTH are done, run install_env.sh (torch cu130 + vllm + transformers, ~4 GB)
#      with the links free
# This script never deletes /root/miniconda3/envs/vllm (v1 did; superseded).
set -u
LOG=/root/autodl-tmp/logs/chain.log
exec >> "$LOG" 2>&1
echo "=== chain v2 start $(date -Is) ==="

echo "=== waiting for all model downloads $(date -Is) ==="
while pgrep -f 'fetch_ms.py|fetch_one.py' > /dev/null; do
  sleep 30
done
echo "=== all model downloads finished $(date -Is) ==="
grep -a ALL_DONE /root/autodl-tmp/logs/model_download.log || echo "WARN: ALL_DONE not in model_download.log"
ls -l /root/autodl-tmp/models/Qwen3-30B-A3B-2507-AWQ/

echo "=== waiting for conda create $(date -Is) ==="
while pgrep -f 'conda create -n vllm' > /dev/null; do
  sleep 15
done
echo "=== conda create finished $(date -Is) ==="

echo "=== launching install_env.sh $(date -Is) ==="
bash /root/autodl-tmp/install_env.sh
echo "=== chain v2 done rc=$? $(date -Is) ==="
