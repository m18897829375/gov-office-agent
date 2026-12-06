#!/bin/bash
# status.sh - one-line-per-shard download progress + env install stage
LOGD=/root/autodl-tmp/logs
echo "=== NOW $(date -Is) ==="
for f in "$LOGD"/model_download.log "$LOGD"/dl_*.log; do
  [ -e "$f" ] || continue
  printf '%-34s ' "$(basename "$f")"
  grep -a 'MB/s' "$f" | tail -1
done
echo
echo "--- shard files (bytes on disk) ---"
ls -l --block-size=1 /root/autodl-tmp/models/Qwen3-30B-A3B-2507-AWQ/ | awk '{print $5, $9}'
echo
echo "--- allocated ---"
du -sh /root/autodl-tmp/models/Qwen3-30B-A3B-2507-AWQ
df -h /root/autodl-tmp | tail -1
echo
echo "--- procs ---"
pgrep -af 'fetch_ms.py|fetch_one.py|conda create|install_env.sh|chain_install.sh|pip install' | grep -v pgrep
echo
echo "--- chain log tail ---"
tail -5 "$LOGD/chain.log" 2>/dev/null
echo
echo "--- install log tail ---"
grep -aE 'STAGE|ALL_DONE|FAIL|Successfully installed' "$LOGD/install_env.log" 2>/dev/null | tail -6
