#!/bin/bash
# probe_pkgs.sh - check availability of required versions before committing
PY=/root/miniconda3/bin/python3
export PATH=/root/miniconda3/bin:$PATH
echo "=== pip config ==="
$PY -m pip config list 2>&1
echo
echo "=== aliyun mirror: vllm versions (tail) ==="
timeout 40 curl -s https://mirrors.aliyun.com/pypi/simple/vllm/ | grep -o 'vllm-0\.3[0-9][^"#<]*' | sed 's/#.*//' | sort -u | tail -40
echo
echo "=== aliyun: has vllm 0.31.0? ==="
timeout 40 curl -s https://mirrors.aliyun.com/pypi/simple/vllm/ | grep -c 'vllm-0\.31\.0' || true
echo
echo "=== aliyun: torch 2.13.0 files ==="
timeout 40 curl -s https://mirrors.aliyun.com/pypi/simple/torch/ | grep -o 'torch-2\.13\.0[^"#<]*' | sed 's/#.*//' | sort -u | head -20
echo
echo "=== aliyun: transformers 5.17.0 ==="
timeout 40 curl -s https://mirrors.aliyun.com/pypi/simple/transformers/ | grep -o 'transformers-5\.17\.0[^"#<]*' | sed 's/#.*//' | sort -u | head -20
echo
echo "=== pytorch cu130 index: torch 2.13.0 ==="
timeout 40 curl -s https://download.pytorch.org/whl/cu130/torch/ | grep -o 'torch-2\.13\.0[^"#<]*' | sed 's/#.*//' | sort -u | head -20
echo
echo "=== conda channel reachability ==="
for u in "https://mirrors.tuna.tsinghua.edu.cn/anaconda/pkgs/main/linux-64/repodata.json" "https://mirrors.aliyun.com/anaconda/pkgs/main/linux-64/repodata.json" ; do
  code=$(timeout 30 curl -s -o /dev/null -w '%{http_code}' "$u")
  echo "$u -> $code"
done
echo
echo "=== conda search python 3.12 (dry) ==="
timeout 120 $PY -m conda search "python=3.12" 2>&1 | tail -5
