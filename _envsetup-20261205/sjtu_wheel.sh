#!/bin/bash
B=https://mirror.sjtu.edu.cn/pytorch-wheels/cu130
echo "=== exact href for torch cp312 x86_64 ==="
H=$(curl -s -m 25 "$B/torch/" | grep -oE 'href="[^"]*torch-2\.13\.0%2Bcu130-cp312-cp312-manylinux_2_28_x86_64\.whl[^"]*"' | head -1 | sed -E 's/^href="//; s/"$//')
echo "href=$H"
case "$H" in
  http*) FULL="$H" ;;
  /*)   FULL="https://mirror.sjtu.edu.cn$H" ;;
  *)    FULL="$B/torch/$H" ;;
esac
echo "full=$FULL"
echo "=== wheel HEAD ==="
curl -sI -m 15 "$FULL" | grep -iE 'HTTP/|content-length|location' | head -5
echo "=== wheel 40MB ranged speed ==="
curl -sL -o /dev/null -m 30 -r 0-40000000 -w 'code=%{http_code} speed=%{speed_download}B/s got=%{size_download}\n' "$FULL"
echo
echo "=== do nvidia cu13 wheels exist on this mirror? ==="
for p in nvidia-cudnn-cu13 nvidia-cublas-cu13 nvidia-nccl-cu13; do
  printf '%-22s ' "$p"
  curl -s -m 15 "$B/$p/" | grep -oE 'href="[^"]*\.whl[^"]*"' | head -1 | cut -c1-100
  echo
done
echo "=== DONE ==="
