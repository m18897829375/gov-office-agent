#!/bin/bash
set -u
P=$(pgrep -f 'uv pip install' | head -1)
echo "uv_pid=$P"
if [ -n "$P" ]; then
  ps -o pid,etime,time,pcpu,stat -p "$P"
  echo "--- fds (sockets) ---"
  ls -l /proc/$P/fd 2>/dev/null | grep socket | wc -l
  echo "--- open file sizes ---"
  for f in $(ls -l /proc/$P/fd 2>/dev/null | awk '$NF ~ /^\// {print $NF}' | grep -vE '\.so|/dev/|/etc/|/proc/' | head -10); do
    s=$(stat -c %s "$f" 2>/dev/null); echo "  $s  $f"
  done
fi
echo
echo "=== uv temp dirs ==="
du -sh /tmp/uv-* 2>/dev/null | tail -5
ls -lt /tmp | head -6
echo
echo "=== cache newest files ==="
find /root/.cache/uv -type f -newermt '-10 minutes' 2>/dev/null | wc -l
find /root/.cache/uv -type f -newermt '-2 minutes' 2>/dev/null | head -5
echo
echo "=== estd connections to :443 ==="
cat /proc/net/tcp | awk 'NR>1 && $4=="01" && $3 ~ /:01BB$/ {c++} END {print c+0}'
echo
echo "=== log ==="
tail -3 /root/autodl-tmp/logs/uv_final.log
