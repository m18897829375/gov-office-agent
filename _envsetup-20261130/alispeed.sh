#!/bin/bash
# alispeed.sh - 20 s observation of a real pip download from the aliyun mirror
PY=/root/miniconda3/envs/vllm/bin/python
rm -rf /tmp/alitest && mkdir -p /tmp/alitest
setsid nohup $PY -m pip download --no-deps --no-build-isolation \
  -d /tmp/alitest "nvidia-cudnn-cu13==9.20.0.48" \
  -i https://mirrors.aliyun.com/pypi/simple --trusted-host mirrors.aliyun.com \
  > /tmp/alispeed.log 2>&1 < /dev/null &
PID=$!
for i in 1 2 3 4; do
  sleep 6
  echo -n "t=$((i*6))s buffered="
  du -sb /tmp/alitest 2>/dev/null | cut -f1
done
kill -9 $PID 2>/dev/null
tail -3 /tmp/alispeed.log
echo
echo "=== pytorch-index pip progress (running install) ==="
du -sb /tmp/pip-unpack-* 2>/dev/null | sort -rn | head -3
