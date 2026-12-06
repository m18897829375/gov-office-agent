#!/bin/bash
echo "=== does aliyun pypi carry torch 2.13.0+cu130? ==="
curl -s -m 20 http://mirrors.aliyun.com/pypi/simple/torch/ | grep -oE 'torch-2\.13\.0[^"<>]*\.whl' | sort -u | head -6
echo
echo "=== pytorch-wheels mirrors: real index? ==="
for base in https://mirror.sjtu.edu.cn/pytorch-wheels/cu130/ \
            https://mirror.nju.edu.cn/pytorch-wheels/cu130/ \
            https://mirrors.bfsu.edu.cn/pytorch-wheels/cu130/ \
            https://mirrors.tuna.tsinghua.edu.cn/pytorch-wheels/cu130/ ; do
  echo "--- $base"
  H=$(curl -s -m 15 "$base" | head -c 200 | tr -d '\n')
  echo "head: ${H:0:120}"
  F=$(curl -s -m 20 "$base" | grep -oE 'torch-2\.13\.0[^"<>]*cp312[^"<>]*\.whl' | sort -u | head -2)
  echo "files: $F"
done
echo "=== DONE ==="
