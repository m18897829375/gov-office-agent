#!/bin/bash
# launch_model_dl.sh - start resumable ModelScope download of the AWQ-4bit MoE weights
DEST=/root/autodl-tmp/models/Qwen3-30B-A3B-2507-AWQ
LOG=/root/autodl-tmp/logs/model_download.log
REPO=cyankiwi/Qwen3-30B-A3B-Instruct-2507-AWQ-4bit
mkdir -p "$DEST" /root/autodl-tmp/logs
if pgrep -f fetch_ms.py >/dev/null; then
  echo "ALREADY_RUNNING pid=$(pgrep -f fetch_ms.py | tr '\n' ' ')"
else
  setsid nohup /root/miniconda3/bin/python3 /root/autodl-tmp/scripts/fetch_ms.py \
    --repo "$REPO" --dest "$DEST" > "$LOG" 2>&1 < /dev/null &
  echo "LAUNCHED pid=$!"
fi
sleep 20
echo "--- log tail after 20s ---"
grep -av '^\s*$' "$LOG" | tail -20
echo "--- du ---"
du -sh "$DEST" 2>/dev/null
df -h /root/autodl-tmp | tail -1
