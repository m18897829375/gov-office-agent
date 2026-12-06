#!/bin/bash
# fanout_shards.sh - start parallel per-shard downloads for the shards not already running.
DEST=/root/autodl-tmp/models/Qwen3-30B-A3B-2507-AWQ
REPO=cyankiwi/Qwen3-30B-A3B-Instruct-2507-AWQ-4bit
LOGD=/root/autodl-tmp/logs
mkdir -p "$DEST" "$LOGD"
# 00001 is being fetched by the original fetch_ms.py; fan out the other three.
for n in model-00002-of-00004.safetensors model-00003-of-00004.safetensors model-00004-of-00004.safetensors; do
  if pgrep -f "fetch_one.py --repo $REPO --dest $DEST --name $n" > /dev/null; then
    echo "$n already running"
    continue
  fi
  setsid nohup /root/miniconda3/bin/python3 /root/autodl-tmp/scripts/fetch_one.py \
    --repo "$REPO" --dest "$DEST" --name "$n" --workers 20 --seg-mb 16 \
    > "$LOGD/dl_${n%%.safetensors}.log" 2>&1 < /dev/null &
  echo "launched $n pid=$!"
done
sleep 25
echo "--- rates ---"
for f in "$LOGD"/dl_*.log; do echo "[$f]"; grep -a 'MB/s' "$f" | tail -1; done
echo "--- shard 1 (original) ---"
grep -a 'MB/s' "$LOGD/model_download.log" | tail -1
echo "--- disk ---"
df -h /root/autodl-tmp | tail -1
