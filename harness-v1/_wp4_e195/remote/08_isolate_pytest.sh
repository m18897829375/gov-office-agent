#!/usr/bin/env bash
# 隔离 pytest 失败原因：是否由 nonet.so 引起
set +u
cd /root/gov/app || exit 1
PY=/root/gov/venv/bin/python

echo "=== A. 无 LD_PRELOAD 跑 test_policy_opa.py ==="
$PY -m pytest harness-v1/tests/test_policy_opa.py -q 2>&1 | tail -8

echo
echo "=== B. 有 LD_PRELOAD 跑 test_policy_opa.py ==="
LD_PRELOAD=/root/nonet/nonet.so $PY -m pytest harness-v1/tests/test_policy_opa.py -q 2>&1 | tail -8

echo
echo "=== C. 单个用例详细（有 preload）==="
LD_PRELOAD=/root/nonet/nonet.so $PY -m pytest harness-v1/tests/test_policy_opa.py::test_only_minimal_input_is_sent -q 2>&1 | tail -30
