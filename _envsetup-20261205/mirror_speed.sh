#!/bin/bash
echo "=== base pip config ==="
/root/miniconda3/bin/python -m pip config list 2>/dev/null || echo none
cat /etc/pip.conf 2>/dev/null || true
cat /root/.pip/pip.conf 2>/dev/null || true
cat /root/.config/pip/pip.conf 2>/dev/null || true
echo
echo "=== download speed test (45s cap each, vllm wheel, --no-deps) ==="
PY=/root/miniconda3/envs/vllm/bin/python
IDX=(
  "https://mirrors.aliyun.com/pypi/simple/"
  "https://pypi.tuna.tsinghua.edu.cn/simple/"
  "https://mirrors.huaweicloud.com/repository/pypi/simple/"
  "https://mirrors.cloud.tencent.com/pypi/simple/"
  "http://mirrors.autodl.com/pypi/simple/"
)
i=0
for u in "${IDX[@]}"; do
  i=$((i+1))
  d=/tmp/dlt$i
  rm -rf "$d"; mkdir -p "$d"
  start=$(date +%s)
  timeout 45 $PY -m pip download --no-deps -q -d "$d" "vllm==0.31.0" --index-url "$u" --trusted-host "$(echo $u | sed -E 's#https?://([^/]+)/.*#\1#')" >/tmp/dlt$i.log 2>&1
  rc=$?
  end=$(date +%s)
  bytes=$(du -sb "$d" 2>/dev/null | cut -f1)
  secs=$((end-start)); [ $secs -eq 0 ] && secs=1
  printf '%-52s rc=%-3s %8.1f MB in %ss -> %.2f MB/s\n' "$u" "$rc" "$(echo "$bytes/1048576" | bc -l)" "$secs" "$(echo "$bytes/1048576/$secs" | bc -l)"
  tail -1 /tmp/dlt$i.log 2>/dev/null | cut -c1-120
done
echo "=== DONE ==="
