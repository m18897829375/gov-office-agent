#!/bin/bash
# watchpip.sh - which pip-unpack dir is live and how fast is it growing
echo "=== pip-unpack dirs (mtime) ==="
ls -ldt /tmp/pip-unpack-* 2>/dev/null | head -4
NEW=$(ls -dt /tmp/pip-unpack-* 2>/dev/null | head -1)
echo "newest=$NEW"
a=$(du -sb "$NEW" 2>/dev/null | cut -f1)
sleep 20
b=$(du -sb "$NEW" 2>/dev/null | cut -f1)
echo "delta over 20s = $(( (b-a)/1024 )) KB  => $(( (b-a)/20/1024 )) KB/s"
echo
echo "=== progress bar line ==="
tr '\r' '\n' < /root/autodl-tmp/logs/install_env2.log | grep -a 'MB/' | tail -2
echo
echo "=== elapsed ==="
ps -o pid,etime,cmd -p $(pgrep -f 'pip install "torch' | head -1) 2>/dev/null || pgrep -af 'pip install' | head -2
