#!/bin/bash
# recon.sh - WP0 新实例侦察 (2026-11-30)
echo "=== 1. identity ==="
hostname; cat /etc/machine-id 2>/dev/null; date -Is; uptime
echo
echo "=== 2. os ==="
cat /etc/os-release | head -4
uname -a
echo
echo "=== 3. gpu ==="
nvidia-smi
echo
echo "=== 4. cpu/mem ==="
nproc
free -g
echo
echo "=== 5. disk ==="
df -h
echo
echo "=== 6. conda / python ==="
ls -d /root/miniconda3 2>/dev/null
/root/miniconda3/bin/python3 -V 2>&1
/root/miniconda3/bin/conda --version 2>&1
/root/miniconda3/bin/conda env list 2>&1
which python python3 pip pip3 2>&1
python3 -V 2>&1
echo
echo "=== 7. existing autodl-tmp ==="
ls -la /root/autodl-tmp/ 2>&1
du -sh /root/autodl-tmp/* 2>/dev/null
echo
echo "=== 8. pip config ==="
cat /etc/pip.conf 2>&1
cat /root/.pip/pip.conf 2>&1
cat /root/.config/pip/pip.conf 2>&1
echo
echo "=== 9. cuda ==="
ls -d /usr/local/cuda* 2>&1
/usr/local/cuda/bin/nvcc --version 2>&1 | tail -3
echo
echo "=== 10. pip mirror reachability ==="
timeout 20 curl -s -o /dev/null -w 'aliyun_pypi=%{http_code} t=%{time_total}\n' https://mirrors.aliyun.com/pypi/simple/vllm/ 2>&1
timeout 20 curl -s -o /dev/null -w 'modelscope=%{http_code} t=%{time_total}\n' https://www.modelscope.cn 2>&1
timeout 20 curl -s -o /dev/null -w 'pytorch_cu130=%{http_code} t=%{time_total}\n' https://download.pytorch.org/whl/cu130/ 2>&1
timeout 15 curl -s -o /dev/null -w 'huggingface=%{http_code}\n' https://huggingface.co 2>&1 || echo "huggingface=UNREACHABLE"
echo
echo "=== 11. conda channel reachability ==="
timeout 20 curl -s -o /dev/null -w 'repo_anaconda=%{http_code}\n' https://repo.anaconda.com/pkgs/main/linux-64/repodata.json 2>&1
timeout 20 curl -s -o /dev/null -w 'tuna_anaconda=%{http_code}\n' https://mirrors.tuna.tsinghua.edu.cn/anaconda/pkgs/main/linux-64/repodata.json 2>&1
echo
echo "=== 12. pid1 / systemd ==="
cat /proc/1/comm
ps -p 1 -o pid,comm,args 2>&1
systemctl is-system-running 2>&1
echo
echo "=== 13. misc ==="
ls -la /root/ | head -20
cat /etc/network_turbo 2>/dev/null || echo "no network_turbo"
