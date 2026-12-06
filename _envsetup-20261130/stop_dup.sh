#!/bin/bash
# stop_dup.sh - stop the original sequential fetch_ms.py (it advanced to shard 3 and is
# duplicating fetch_one.py's work) and drop the incomplete file it leaves behind, so
# fetch_one.py's .part rename produces the only shard-3 file.
set -u
pkill -f 'scripts/fetch_ms.py' && echo "killed fetch_ms.py" || echo "fetch_ms.py not running"
sleep 2
D=/root/autodl-tmp/models/Qwen3-30B-A3B-2507-AWQ
for f in model-00002-of-00004.safetensors model-00003-of-00004.safetensors model-00004-of-00004.safetensors; do
  if [ -e "$D/$f.part" ]; then
    if [ -e "$D/$f" ]; then
      echo "removing incomplete non-.part copy of $f (owner: fetch_ms.py)"
      rm -f "$D/$f"
    fi
  fi
done
ls -l "$D" | awk '{print $5, $9}'
