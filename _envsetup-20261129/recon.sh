#!/bin/bash
echo "=== date ==="; date
echo "=== container ==="; hostname
echo "=== os ==="; . /etc/os-release 2>/dev/null; echo "$PRETTY_NAME"; uname -r
echo "=== gpu ==="; nvidia-smi 2>&1 | head -20 || echo NO_NVIDIA_SMI
echo "=== driver ==="; nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader 2>&1
echo "=== cuda host ==="; ls -d /usr/local/cuda* 2>/dev/null; (/usr/local/cuda/bin/nvcc --version 2>/dev/null | tail -2) || echo "no nvcc"
echo "=== cpu/mem ==="; nproc; free -g | head -2; cat /sys/fs/cgroup/memory.max 2>/dev/null
echo "=== disk ==="; df -h /root/autodl-tmp / 2>/dev/null
echo "=== python ==="; which python3 python 2>&1; python3 -V 2>&1; /root/miniconda3/bin/python -V 2>&1
echo "=== vllm proc ==="; pgrep -af "vllm|api_server" || echo "no vllm process"
echo "=== port 6017 ==="; (ss -ltnp 2>/dev/null | grep 6017) || echo "6017 not listening"
echo "=== autodl-tmp ==="; ls -la /root/autodl-tmp 2>/dev/null
echo "=== scripts ==="; ls -la /root/autodl-tmp/scripts 2>/dev/null
echo "=== model ==="; ls -l /root/autodl-tmp/models/Qwen3-30B-A3B-2507-AWQ 2>/dev/null | head -25
echo "=== venv ==="; /root/autodl-tmp/venv/bin/python -V 2>&1
echo "=== logs ==="; ls -la /root/autodl-tmp/logs 2>/dev/null | tail -15
echo "=== authorized_keys ==="; cut -c1-90 ~/.ssh/authorized_keys 2>/dev/null
echo "=== DONE ==="
