#!/bin/bash
set -u
cd /root/autodl-tmp/scripts || exit 1
echo "=== before ==="
ls -l start_moe.sh
md5sum start_moe.sh
if grep -q -- "--scheduling-policy" start_moe.sh; then
  echo "ALREADY_PATCHED"
  exit 0
fi
cp -a start_moe.sh start_moe.sh.e20261129-pre-priority
/root/miniconda3/bin/python - <<'PY'
p = '/root/autodl-tmp/scripts/start_moe.sh'
s = open(p).read()
anchor = '  --trust-remote-code \\\n'
n = s.count(anchor)
print('anchor_count=%d' % n)
assert n == 1, 'anchor not unique'
s = s.replace(anchor, anchor + '  --scheduling-policy priority \\\n', 1)
open(p, 'w').write(s)
print('patched')
PY
echo "=== after ==="
md5sum start_moe.sh start_moe.sh.e20261129-pre-priority
stat -c 'size=%s' start_moe.sh
diff -u start_moe.sh.e20261129-pre-priority start_moe.sh > /tmp/prio.diff
echo "added=$(grep -c '^+[^+]' /tmp/prio.diff) removed=$(grep -c '^-[^-]' /tmp/prio.diff)"
cat /tmp/prio.diff
if bash -n start_moe.sh; then echo "bash_n=OK"; else echo "bash_n=FAIL"; exit 2; fi
echo "=== DONE ==="
