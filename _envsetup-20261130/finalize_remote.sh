#!/bin/bash
# finalize_remote.sh - run everything remote-side once the env is installed:
#   versions -> start engine -> wait /health 200 -> cmdline/KV/kernel evidence
# Writes /root/autodl-tmp/evidence/{versions,cmdline,kernel,health}.txt
set -u
E=/root/autodl-tmp/evidence
mkdir -p "$E"
LOG=/root/autodl-tmp/logs/finalize.log
exec > >(tee -a "$LOG") 2>&1
echo "=== finalize start $(date -Is) ==="

echo "--- 1. versions ---"
bash /root/autodl-tmp/versions.sh > "$E/versions.txt" 2>&1
tail -5 "$E/versions.txt"
grep -aE 'torch.cuda.is_available|^torch |^vllm|^transformers' "$E/versions.txt" || true

echo "--- 2. start engine (start_moe.sh does its own 600 s health poll) ---"
bash /root/autodl-tmp/scripts/start_moe.sh > "$E/engine_start.txt" 2>&1
echo "start_moe_rc=$?"
tail -20 "$E/engine_start.txt"

echo "--- 3. health ---"
{
  echo "health_http=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1:6017/health)"
  echo
  echo "=== /v1/models ==="
  curl -s --max-time 10 http://127.0.0.1:6017/v1/models
  echo
  echo "=== date ==="
  date -Is
} > "$E/health.txt" 2>&1
cat "$E/health.txt"

echo "--- 4. cmdline / KV / kernel evidence ---"
bash /root/autodl-tmp/evidence.sh > "$E/evidence_raw.txt" 2>&1
echo "evidence_rc=$?"
sed -n '1,40p' "$E/evidence_raw.txt"

echo "=== finalize done $(date -Is) ==="
echo "FINALIZE_DONE"
