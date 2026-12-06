#!/bin/bash
# launch_wheels.sh - start the wheel prefetch (get_wheels.py) detached and report early progress
LOG=/root/autodl-tmp/logs/wheels.log
mkdir -p /root/autodl-tmp/logs /root/autodl-tmp/wheels
if pgrep -f get_wheels.py > /dev/null; then
  echo "ALREADY_RUNNING pid=$(pgrep -f get_wheels.py | tr '\n' ' ')"
else
  setsid nohup /root/miniconda3/envs/vllm/bin/python /root/autodl-tmp/get_wheels.py \
    > "$LOG" 2>&1 < /dev/null &
  echo "LAUNCHED pid=$!"
fi
sleep 40
echo "--- wheels.log ---"
tail -20 "$LOG"
echo "--- wheels dir ---"
ls -l --block-size=1 /root/autodl-tmp/wheels 2>/dev/null | tail -8
du -sh /root/autodl-tmp/wheels 2>/dev/null
