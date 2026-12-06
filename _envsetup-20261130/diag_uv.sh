#!/bin/bash
# diag_uv.sh - is uv making progress or blocked on the network?
set -u
P=$(pgrep -f 'uv pip install' | head -1)
echo "uv_pid=$P"
if [ -n "$P" ]; then
  echo "--- /proc/$P/status (state, cpu) ---"
  grep -E 'State|Threads|VmRSS' /proc/$P/status
  ps -o pid,etime,time,pcpu,stat,wchan:24 -p "$P"
  echo "--- open sockets of uv (from /proc) ---"
  ls -l /proc/$P/fd 2>/dev/null | grep -c socket || true
  cat /proc/$P/net/tcp 2>/dev/null | awk 'NR>1 && $4=="01" {print $2, $3}' | head -20
  echo "--- stack ---"
  cat /proc/$P/stack 2>/dev/null | head -5 || echo "(no stack)"
  echo "--- wchan ---"
  cat /proc/$P/wchan 2>/dev/null; echo
fi
echo
echo "=== uv cache detail ==="
du -sh /root/.cache/uv/* 2>/dev/null
find /root/.cache/uv -newermt '-3 minutes' -type f 2>/dev/null | head -10
echo
echo "=== does download.pytorch.org respond fast? ==="
for u in "https://download.pytorch.org/whl/cu130/torch/" "https://download.pytorch.org/whl/cu130/" ; do
  echo -n "$u -> "
  curl -s -o /dev/null --max-time 20 -w 'code=%{http_code} size=%{size_download} t=%{time_total}\n' "$u" || echo TIMEOUT
done
echo
echo "=== log ==="
tail -5 /root/autodl-tmp/logs/uv_final.log
