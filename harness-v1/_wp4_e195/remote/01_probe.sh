#!/usr/bin/env bash
# 远端环境探针（WP4）
set +e
cd /root/gov-deploy || exit 1
chmod +x install.sh

echo "=== checksums: sha256sum -c (linux-cp312) ==="
sha256sum -c bundle/checksums-linux-cp312.txt > /tmp/ck.log 2>&1
echo "rc=$?"
echo "OK lines=$(grep -c ': OK$' /tmp/ck.log)  FAILED lines=$(grep -c 'FAILED' /tmp/ck.log)"
tail -2 /tmp/ck.log

echo "=== iproute2 ==="
dpkg -l iproute2 2>/dev/null | tail -2
command -v ip || echo "ip: MISSING"

echo "=== try apt-get install iproute2 (cap 90s) ==="
timeout 90 apt-get install -y --no-install-recommends iproute2 2>&1 | tail -6
command -v ip || echo "ip: STILL-MISSING"

echo "=== unshare -n availability ==="
unshare -n bash -c 'echo netns-ok; ls /sys/class/net; uptime' 2>&1

echo "=== docker ==="
command -v docker || echo "docker: MISSING"
ls -l /var/run/docker.sock 2>&1

echo "=== supervisord ==="
ls -l /usr/bin/supervisord; head -c 120 /usr/bin/supervisord | strings | head -3

echo "=== engine 6017 ==="
curl -s -o /dev/null -w "6017=%{http_code}\n" --max-time 3 127.0.0.1:6017/health
