#!/bin/bash
set -u
cd /root/autodl-tmp || exit 1
echo "=== stop old engine ==="
OLD=$(cat moe_49983.pid 2>/dev/null)
echo "old_pid=$OLD"
if [ -n "${OLD:-}" ] && kill -0 "$OLD" 2>/dev/null; then
  kill "$OLD"
  for i in $(seq 1 30); do
    kill -0 "$OLD" 2>/dev/null || break
    sleep 1
  done
  kill -9 "$OLD" 2>/dev/null || true
fi
for i in $(seq 1 30); do
  if ! (curl -s -o /dev/null --max-time 1 http://127.0.0.1:6017/health); then break; fi
  sleep 1
done
echo "port_free=$(curl -s -o /dev/null -w '%{http_code}' --max-time 2 http://127.0.0.1:6017/health || echo none)"
echo "=== preserve old log ==="
[ -f logs/moe_49983.log ] && cp -a logs/moe_49983.log logs/moe_49983.log.pre-20261129-priority && ls -l logs/moe_49983.log.pre-20261129-priority
echo "=== start with priority ==="
bash scripts/start_moe.sh > logs/start_moe_boot_20261129_priority.log 2>&1
echo "script_exit=$?"
grep -E "READY|TIMEOUT|STARTED" logs/start_moe_boot_20261129_priority.log | head -5
echo "=== new pid / cmdline ==="
NEW=$(cat moe_49983.pid)
echo "new_pid=$NEW"
tr '\0' ' ' < /proc/$NEW/cmdline; echo
echo "=== priority flag check ==="
if tr '\0' ' ' < /proc/$NEW/cmdline | grep -q -- "--scheduling-policy priority"; then echo "PRIORITY=PRESENT"; else echo "PRIORITY=MISSING"; fi
echo "=== log key lines ==="
grep -E "Starting vLLM server|init engine took|GPU KV cache size|scheduling|error|Traceback" logs/moe_49983.log | tail -6
echo "=== gpu ==="
nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader
echo "=== DONE ==="
