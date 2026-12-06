#!/usr/bin/env bash
set +e
echo "=== id/caps ==="
id; grep Cap /proc/self/status
echo "=== userns sysctls ==="
cat /proc/sys/kernel/unprivileged_userns_clone 2>/dev/null
cat /proc/sys/user/max_user_namespaces 2>/dev/null
echo "=== unshare variants ==="
for f in "-n" "-U -n" "-Urn" "--map-root-user -n" "-m" "-p -f"; do
  printf "unshare %-22s -> " "$f"
  unshare $f true 2>&1 | head -1
  echo "rc=$?"
done
echo "=== seccomp ==="
grep -E 'Seccomp' /proc/self/status
echo "=== tools ==="
for c in gcc cc g++ strace iptables nft nsenter ip6tables python3.8 base64; do printf "%-10s %s\n" "$c" "$(command -v $c || echo MISSING)"; done
echo "=== net egress baseline (host) ==="
curl -s -o /dev/null -w "pypi=%{http_code}\n" --max-time 6 https://pypi.org/simple/ 
