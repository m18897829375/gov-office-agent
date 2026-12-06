#!/bin/bash
B=https://mirror.sjtu.edu.cn/pytorch-wheels/cu130
echo "=== torch page (cp312 files) ==="
curl -s -m 25 "$B/torch/" | grep -oE 'torch-2\.13\.0[^"<>]*cp312[^"<>]*\.whl' | sort -u | head -5
echo
echo "=== direct url ==="
U=$(curl -s -m 25 "$B/torch/" | grep -oE 'href="[^"]*torch-2\.13\.0[^"]*cp312[^"]*manylinux[^"]*x86_64[^"]*\.whl"' | head -1 | sed -E 's/^href="//; s/"$//')
echo "rel=$U"
case "$U" in
  http*) FULL="$U" ;;
  *) FULL="$B/torch/$U" ;;
esac
echo "full=$FULL"
echo "=== ranged 30MB speed test ==="
curl -s -o /dev/null -m 25 -r 0-30000000 -w 'code=%{http_code} speed=%{speed_download}B/s got=%{size_download}\n' "$FULL"
echo "=== HEAD ==="
curl -sI -m 15 "$FULL" | head -6
echo "=== DONE ==="
