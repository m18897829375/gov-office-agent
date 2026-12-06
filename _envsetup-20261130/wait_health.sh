#!/bin/bash
# wait_health.sh - poll /health until 200 (max 600 s) and report the boot markers
set -u
for i in $(seq 1 120); do
  C=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 http://127.0.0.1:6017/health || echo 000)
  if [ "$C" = "200" ]; then
    echo "READY_AT=$(date '+%F %T %Z')"
    echo "HEALTH=200 after $((i*5))s of polling"
    break
  fi
  if ! pgrep -f 'vllm.entrypoints.openai.api_server' > /dev/null; then
    echo "ENGINE_DIED at poll $i http=$C"
    break
  fi
  sleep 5
done
echo
echo "=== engine_boot.log markers ==="
grep -aE 'JIT_TOOLCHAIN|STARTED_AT|READY_AT|STARTUP_SECONDS|WAITING|TIMEOUT|ENGINE_DIED' /root/autodl-tmp/logs/engine_boot.log | tail -8
echo
echo "=== health / models ==="
curl -s -o /dev/null -w 'health_http=%{http_code}\n' --max-time 5 http://127.0.0.1:6017/health
curl -s --max-time 10 http://127.0.0.1:6017/v1/models
echo
echo "=== pid ==="
pgrep -f 'vllm.entrypoints.openai.api_server' | head -3
