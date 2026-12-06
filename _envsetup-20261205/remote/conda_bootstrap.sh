#!/bin/bash
# conda_bootstrap.sh v2 - create the python 3.12 env with retries.
# conda 4.10.3 does NOT accept --retries/--timeout on `create`; they are config keys,
# so set them once with `conda config`. Failures seen: HTTP 000 CONNECTION FAILED on
# python-3.12.16-hcd0331c_0.conda from the tuna mirror while the model shards were
# saturating the container egress. Retrying (with completed packages cached in
# /root/miniconda3/pkgs) is enough.
set -u
LOG=/root/autodl-tmp/logs/conda_create.log
PATH=/root/miniconda3/bin:$PATH
export PATH

/root/miniconda3/bin/conda config --set remote_connect_timeout_secs 90   >/dev/null 2>&1
/root/miniconda3/bin/conda config --set remote_read_timeout_secs 120     >/dev/null 2>&1
/root/miniconda3/bin/conda config --set remote_max_retries 8             >/dev/null 2>&1

for i in $(seq 1 10); do
  if /root/miniconda3/envs/vllm/bin/python -V 2>/dev/null | grep -q '3\.12'; then
    echo "=== attempt $i: env already OK ===" | tee -a "$LOG"
    /root/miniconda3/envs/vllm/bin/python -V | tee -a "$LOG"
    exit 0
  fi
  echo "=== attempt $i start $(date -Is) ===" | tee -a "$LOG"
  /root/miniconda3/bin/conda create -n vllm python=3.12 -y >> "$LOG" 2>&1
  rc=$?
  echo "=== attempt $i rc=$rc $(date -Is) ===" | tee -a "$LOG"
  if /root/miniconda3/envs/vllm/bin/python -V 2>/dev/null | grep -q '3\.12'; then
    echo "CONDA_ENV_OK" | tee -a "$LOG"
    /root/miniconda3/envs/vllm/bin/python -V | tee -a "$LOG"
    exit 0
  fi
  rm -rf /root/miniconda3/envs/vllm
  sleep $((i * 5))
done
echo "CONDA_ENV_FAILED after 10 attempts" | tee -a "$LOG"
exit 1
