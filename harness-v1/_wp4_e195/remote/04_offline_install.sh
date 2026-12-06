#!/usr/bin/env bash
# WP4 步骤 1：Linux 离线安装 + 断网证明
#
# 目标机事实：容器内无 CAP_SYS_ADMIN 且 seccomp 生效 → `unshare -n` 返回 EPERM，
# 无法建网络命名空间。因此按"同一证明强度"改用 LD_PRELOAD 在 syscall 层
# 拦截 connect()/getaddrinfo()：只放行回环与 AF_UNIX，外部一律 ENETUNREACH。
# 原样命令仍然先跑一次并留证（01-unshare-attempt.log）。
set -u
EV=/root/gov-deploy/wp4/evidence
mkdir -p "$EV"
PY=/root/miniconda3/envs/vllm/bin/python
cd /root/gov-deploy || exit 1

{
  echo "### host=$(hostname) date=$(date -Iseconds) kernel=$(uname -r)"
  echo "### install python: $($PY -V 2>&1) ($PY)"
  echo
  echo "=== [0] 规格命令原样试跑（记录为何不可用）==="
  unshare -n bash -c 'ip link set lo up; cd /root/gov-deploy && ./install.sh --target /root/gov --bundle ./bundle --offline --verify'
  echo "unshare-exit=$?"
  echo "--- capability: $(grep CapEff /proc/self/status)  seccomp: $(grep Seccomp: /proc/self/status)"
} 2>&1 | tee "$EV/01-unshare-attempt.log"

echo
echo "=== [0b] 包完整性（离线 sha256）==="
( cd bundle && sha256sum -c checksums-linux-cp312.txt > "$EV/00-checksums.log" 2>&1; echo "checksum_rc=$?" >> "$EV/00-checksums.log" )
tail -2 "$EV/00-checksums.log"
echo "OK=$(grep -c ': OK$' "$EV/00-checksums.log") FAILED=$(grep -c 'FAILED' "$EV/00-checksums.log")"

echo
echo "=== [1] 构建 nonet.so（connect 只放行回环）==="
gcc -shared -fPIC -O2 -Wall -o /root/nonet/nonet.so /root/gov-deploy/wp4/nonet.c -ldl 2>&1 | tee "$EV/02-nonet-build.log"
ls -l /root/nonet/nonet.so | tee -a "$EV/02-nonet-build.log"

echo
echo "=== [2] 断网自检：外网必须失败、回环必须可用 ==="
{
  echo "-- 外部 HTTP(S)（curl 走 getaddrinfo）:"
  LD_PRELOAD=/root/nonet/nonet.so curl -sS -o /dev/null -w 'pypi_http=%{http_code}\n' --max-time 8 https://pypi.org/simple/
  echo "curl_rc=$?"
  echo "-- 外部 TCP（按 IP 直连，绕过 DNS）:"
  LD_PRELOAD=/root/nonet/nonet.so "$PY" - <<'PY'
import socket
for host, port in [("151.101.0.223", 443), ("8.8.8.8", 53)]:
    try:
        s = socket.create_connection((host, port), 3); s.close()
        print(f"{host}:{port} -> CONNECTED (BAD)")
    except OSError as e:
        print(f"{host}:{port} -> blocked ({e})")
PY
  echo "-- DNS 解析:"
  LD_PRELOAD=/root/nonet/nonet.so "$PY" -c "import socket;print(socket.getaddrinfo('pypi.org',443))" 2>&1 | tail -1
  echo "-- 回环 connect（应允许）:"
  "$PY" - <<'PY'
import socket
s = socket.socket(); s.settimeout(1)
try:
    s.connect(("127.0.0.1", 1))
    print("loopback -> connected (unexpected)")
except OSError as e:
    print(f"loopback -> allowed, 端口未监听 ({e})")
PY
  echo "-- 断网下 pip 访问索引（应失败）:"
  LD_PRELOAD=/root/nonet/nonet.so "$PY" -m pip download --no-deps -d /tmp/pipprobe attrs 2>&1 | tail -3
} 2>&1 | tee "$EV/03-nonet-selftest.log"

echo
echo "=== [3] 离线安装（断网 + PIP_NO_INDEX=1 + 死代理）==="
export PIP_NO_INDEX=1 PIP_DISABLE_PIP_VERSION_CHECK=1
# 注意：**不设** http_proxy 假代理。首轮实测发现它会把 pytest 里"本地回环 HTTP stub
# server"的用例一起掐死（13 个 OPA 用例被误判 FAIL）。断网交给 nonet.so 在 connect() 层做。
export LD_PRELOAD=/root/nonet/nonet.so
timeout 2400 ./install.sh --target /root/gov --bundle ./bundle --offline --python "$PY" --verify 2>&1 | tee "$EV/04-install-offline.log"
RC=${PIPESTATUS[0]}
echo "install_rc=$RC" | tee -a "$EV/04-install-offline.log"
echo "--- verify-report.passed: $(grep -o '\"passed\": [a-z]*' /root/gov/verify-report.json 2>/dev/null | head -1)" | tee -a "$EV/04-install-offline.log"

echo
echo "=== [4] 装完后离线证明（pip 无索引 + 包清单）==="
{
  echo "-- PIP_NO_INDEX / 索引配置:"
  env | grep -i '^PIP_' | sort
  "$PY" -m pip config list 2>&1 | head -5
  echo "-- 断网 + --no-index 装一个不在 wheels 里的包（必须失败，且无任何下载尝试）:"
  LD_PRELOAD=/root/nonet/nonet.so /root/gov/venv/bin/python -m pip install --no-index --find-links ./bundle/wheels-linux-cp312 requests 2>&1 | tail -4
  echo "-- 已装包数:"
  /root/gov/venv/bin/python -m pip list --format=freeze | wc -l
} 2>&1 | tee "$EV/05-pip-offline-proof.log"

echo
echo "=== [5] install-info.json ==="
cat /root/gov/install-info.json | tee "$EV/06-install-info.json"
exit "$RC"
