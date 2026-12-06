#!/bin/bash
# start_engine_bg.sh - start the engine detached so the ssh call returns immediately,
# then report early progress. start_moe.sh itself polls /health for up to 600 s.
set -u
LOG=/root/autodl-tmp/logs/engine_boot.log
if pgrep -f 'vllm.entrypoints.openai.api_server' > /dev/null; then
  echo "ENGINE_ALREADY_RUNNING pid=$(pgrep -f 'vllm.entrypoints.openai.api_server' | tr '\n' ' ')"
  exit 0
fi
echo "--- bash -n ---"
bash -n /root/autodl-tmp/scripts/start_moe.sh && echo BASH_N_OK
md5sum /root/autodl-tmp/scripts/start_moe.sh
setsid nohup bash /root/autodl-tmp/scripts/start_moe.sh > "$LOG" 2>&1 < /dev/null &
echo "launched boot pid=$!"
sleep 45
echo "--- engine_boot.log (head: JIT branch) ---"
grep -aE 'JIT_TOOLCHAIN|STARTED_AT|STARTED:' "$LOG" | head -5
echo "--- moe_6017.log tail ---"
tail -c 1500 /root/autodl-tmp/logs/moe_6017.log 2>/dev/null | tr '\r' '\n' | tail -12
echo "--- health ---"
curl -s -o /dev/null -w 'health=%{http_code}\n' --max-time 3 http://127.0.0.1:6017/health
