#!/bin/bash
echo "=== files ==="
ls -l --block-size=1 /root/autodl-tmp/models/Qwen3-30B-A3B-2507-AWQ/
echo
echo "=== shard2 log tail ==="
tail -6 /root/autodl-tmp/logs/dl_model-00002-of-00004.log
echo
echo "=== shard3/4 log tail ==="
tail -3 /root/autodl-tmp/logs/dl_model-00003-of-00004.log
tail -3 /root/autodl-tmp/logs/dl_model-00004-of-00004.log
echo
echo "=== procs ==="
pgrep -af 'fetch_one|fetch_ms|conda create|conda_bootstrap|install_env|chain_install|pip install' | grep -v pgrep
echo
echo "=== chain tail ==="
tail -6 /root/autodl-tmp/logs/chain.log
echo
echo "=== df ==="
df -h /root/autodl-tmp | tail -1
