#!/bin/bash
echo "=== date ==="; date
echo "=== container ==="; hostname
echo "=== os ==="; . /etc/os-release 2>/dev/null; echo "$PRETTY_NAME"; uname -r
echo "=== gpu ==="; nvidia-smi --query-gpu=name,driver_version,memory.total,memory.used,utilization.gpu --format=csv,noheader 2>&1
echo "=== nvcc ==="; (/usr/local/cuda/bin/nvcc --version 2>/dev/null | tail -2) || echo "no nvcc"
echo "=== cpu/mem ==="; nproc; free -g | head -2; cat /sys/fs/cgroup/memory.max 2>/dev/null; cat /sys/fs/cgroup/memory/memory.limit_in_bytes 2>/dev/null
echo "=== disk ==="; df -h /root/autodl-tmp / 2>/dev/null
echo "=== conda ==="; /root/miniconda3/bin/conda --version 2>&1; /root/miniconda3/bin/python -V 2>&1; ls /root/miniconda3/envs 2>/dev/null || echo "no envs"
echo "=== python3 ==="; which python3 2>&1; python3 -V 2>&1
echo "=== autodl-tmp ==="; ls -la /root/autodl-tmp 2>/dev/null | head -20
echo "=== model ==="; du -sh /root/autodl-tmp/models/* 2>/dev/null; ls /root/autodl-tmp/models 2>/dev/null
echo "=== scripts ==="; ls -la /root/autodl-tmp/scripts 2>/dev/null | head -15
echo "=== ports ==="; (ss -ltnp 2>/dev/null | grep -E ':6017|:6020') || echo "6017/6020 not listening"
echo "=== procs ==="; pgrep -af "vllm|pacer" || echo "no vllm/pacer"
echo "=== net probe ==="; timeout 8 curl -s -o /dev/null -w 'pypi=%{http_code} ' https://pypi.tuna.tsinghua.edu.cn/simple/ 2>/dev/null; timeout 8 curl -s -o /dev/null -w 'modelscope=%{http_code}\n' https://modelscope.cn 2>/dev/null
echo "=== DONE ==="
