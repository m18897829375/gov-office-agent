#!/bin/bash
# stop_pip_start_uv.sh - stop the single-connection pip install and start the uv installer.
# (Written as a script because `pkill -f <pattern>` matched the ssh one-liner itself and
# killed the caller's shell.)
set -u
for p in $(pgrep -f 'pip install torch==2.13' || true); do kill -9 "$p" 2>/dev/null; echo "killed pip $p"; done
for p in $(pgrep -f 'pip_install2' || true); do kill -9 "$p" 2>/dev/null; echo "killed pip_install2 $p"; done
sleep 2
L=$(pgrep -f 'uv_install.sh' || true)
if [ -n "$L" ]; then echo "uv_install already running: $L"; else
  setsid nohup bash /root/autodl-tmp/uv_install.sh > /root/autodl-tmp/logs/uv.out 2>&1 < /dev/null &
  echo "uv_install launched pid=$!"
fi
sleep 40
echo "--- uv log ---"
tail -25 /root/autodl-tmp/logs/uv_install.log 2>/dev/null
