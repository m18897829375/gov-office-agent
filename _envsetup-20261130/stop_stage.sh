#!/bin/bash
set -u
for p in $(pgrep -f stage_wheels.py || true); do kill -9 "$p" 2>/dev/null; echo "killed stage_wheels $p"; done
rm -rf /root/autodl-tmp/wheels/*.part 2>/dev/null
echo "--- uv status ---"
P=$(pgrep -f 'uv pip install' | head -1)
echo "uv_pid=${P:-none}"
[ -n "$P" ] && ps -o pid,etime,time,pcpu,stat -p "$P"
echo "--- uv cache ---"
du -sh /root/.cache/uv
echo "--- uv log ---"
tail -4 /root/autodl-tmp/logs/uv_final.log
echo "--- site-packages ---"
du -sh /root/miniconda3/envs/vllm/lib/python3.12/site-packages
