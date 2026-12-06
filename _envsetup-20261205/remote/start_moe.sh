#!/bin/bash
# Launch Qwen3-30B-A3B-2507-AWQ (compressed-tensors int4 g32) for the B-MoE experiment.
# Instance: connect.westd.seetacloud.com:19130 (RTX 3090 48G, SM86), port 6017.
# Flag set is byte-for-byte the experiment-log §0.1 production set (14 flags, incl.
# --scheduling-policy priority, no --enforce-eager).
# Tool calling uses the Hermes parser, matching this model's <tool_call> chat template.
# Log: /root/autodl-tmp/logs/moe_6017.log   PID: /root/autodl-tmp/scripts/moe_6017.pid
set -x
VENV=/root/miniconda3/envs/vllm
export PATH=$VENV/bin:$PATH
export CUDA_VISIBLE_DEVICES=0

# --- JIT toolchain guard (flashinfer sampling kernels) --------------------------------
# flashinfer JIT-builds the top-k/top-p sampling kernel on first use and needs a CUDA
# toolkit new enough for the fatbin flag --compress-mode=size (CUDA >= 13).
#
# THIS image ships /usr/local/cuda = 11.8 only (the previous 49983/31621 image had
# 13.0), so the guard takes the else-branch and re-applies the three fixes that were
# first documented for the CUDA-11.8 image in runs/b-moe-20261117/d3_setup.md §10:
#   1. `nvcc fatal : Unknown option '--compress-mode=size'` -> use the pip CUDA 13 nvcc
#   2. `#error "CUDA compiler and CUDA toolkit headers are incompatible"` (nvcc 13.x vs
#      runtime headers) -> NVCC_PREPEND_FLAGS=-DCCCL_DISABLE_CTK_COMPATIBILITY_CHECK
#   3. `/usr/bin/ld: cannot find -lcudart` -> pip CUDA has only lib/, no libcudart.so and
#      no stubs/ -> lib64/ symlinks + lib64/stubs/libcuda.so from the host driver stub.
CUDA_MAJOR=$(/usr/local/cuda/bin/nvcc --version 2>/dev/null | sed -n 's/.*release \([0-9][0-9]*\).*/\1/p')

find_venv_cu13() {
  # torch cu130 wheels unpack the CUDA runtime under site-packages/nvidia/cu13
  local SP
  SP=$("$VENV/bin/python" -c 'import site,sys;print(site.getsitepackages()[0])' 2>/dev/null)
  for c in "$SP/nvidia/cu13" "$SP/nvidia/cuda_nvcc" "$SP/nvidia/cu12"; do
    if [ -x "$c/bin/nvcc" ]; then echo "$c"; return 0; fi
  done
  # last resort: any nvcc under site-packages/nvidia
  local f
  f=$(find "$SP/nvidia" -maxdepth 3 -name nvcc -type f 2>/dev/null | head -1)
  [ -n "$f" ] && { dirname "$(dirname "$f")"; return 0; }
  return 1
}

prepare_jit_libs() {
  local CUDAROOT="$1"
  [ -d "$CUDAROOT/lib64" ] || mkdir -p "$CUDAROOT/lib64"
  for f in "$CUDAROOT"/lib/*; do
    [ -e "$f" ] || continue
    local b; b=$(basename "$f")
    [ -e "$CUDAROOT/lib64/$b" ] || ln -s "../lib/$b" "$CUDAROOT/lib64/$b"
  done
  for v in 13 12; do
    if [ ! -e "$CUDAROOT/lib64/libcudart.so" ] && [ -e "$CUDAROOT/lib64/libcudart.so.$v" ]; then
      ln -s "libcudart.so.$v" "$CUDAROOT/lib64/libcudart.so"
    fi
  done
  if [ ! -e "$CUDAROOT/lib64/stubs/libcuda.so" ]; then
    mkdir -p "$CUDAROOT/lib64/stubs"
    local STUB
    STUB=$(ls /usr/local/cuda-*/lib64/stubs/libcuda.so /usr/local/cuda*/targets/x86_64-linux/lib/stubs/libcuda.so 2>/dev/null | head -1)
    [ -n "$STUB" ] && ln -s "$STUB" "$CUDAROOT/lib64/stubs/libcuda.so"
  fi
}

if [ -n "$CUDA_MAJOR" ] && [ "$CUDA_MAJOR" -ge 13 ]; then
  export CUDA_HOME=/usr/local/cuda
  echo "JIT_TOOLCHAIN=host-cuda-${CUDA_MAJOR}"
else
  VC=$(find_venv_cu13)
  if [ -z "$VC" ]; then
    echo "JIT_TOOLCHAIN=none (host cuda ${CUDA_MAJOR:-?}, no pip cu13 nvcc) -> relying on prebuilt flashinfer"
  else
    export CUDA_HOME="$VC"
    export NVCC_PREPEND_FLAGS="-DCCCL_DISABLE_CTK_COMPATIBILITY_CHECK"
    prepare_jit_libs "$CUDA_HOME"
    echo "JIT_TOOLCHAIN=venv-cu13-fallback home=$CUDA_HOME"
  fi
fi
[ -n "${CUDA_HOME:-}" ] && export PATH=$CUDA_HOME/bin:$PATH

cd /root/autodl-tmp || exit 1
mkdir -p logs scripts logs/flashinfer_cache
export FLASHINFER_WORKSPACE_BASE=/root/autodl-tmp/logs/flashinfer_cache

MODEL=/root/autodl-tmp/models/Qwen3-30B-A3B-2507-AWQ
LOG=/root/autodl-tmp/logs/moe_6017.log
PIDF=/root/autodl-tmp/scripts/moe_6017.pid

START_EPOCH=$(date +%s)
STARTED_AT=$(date '+%F %T %Z')
echo "STARTED_AT=$STARTED_AT"

nohup "$VENV/bin/python" -m vllm.entrypoints.openai.api_server \
  --model "$MODEL" \
  --served-model-name moe-a3b \
  --host 0.0.0.0 \
  --port 6017 \
  --max-model-len 65536 \
  --max-num-seqs 16 \
  --max-num-batched-tokens 8192 \
  --gpu-memory-utilization 0.92 \
  --enable-prefix-caching \
  --enable-chunked-prefill \
  --enable-auto-tool-choice \
  --tool-call-parser hermes \
  --trust-remote-code \
  --scheduling-policy priority \
  > "$LOG" 2>&1 &

echo $! > "$PIDF"
echo "STARTED:$(cat $PIDF)"

# Health poll: /health 200 AND the api_server process must still be alive. If the engine
# dies the loop breaks immediately and dumps the log tail + error lines (no idle wait).
for i in $(seq 1 200); do
  C=$(curl -s -o /dev/null -w '%{http_code}' --max-time 2 http://127.0.0.1:6017/health || true)
  if [ "$C" = "200" ]; then
    END_EPOCH=$(date +%s)
    echo "READY_AT=$(date '+%F %T %Z')"
    echo "STARTUP_SECONDS=$((END_EPOCH - START_EPOCH))"
    curl -s http://127.0.0.1:6017/v1/models
    echo
    exit 0
  fi
  if ! pgrep -f "vllm.entrypoints.openai.api_server" > /dev/null; then
    echo "ENGINE_DIED at i=$i http=$C"
    tail -60 "$LOG"
    echo "--- error lines ---"
    grep -inE 'error|traceback|out of memory|oom' "$LOG" | tail -30
    exit 3
  fi
  if [ $((i % 20)) -eq 0 ]; then echo "WAITING_$i:http=$C"; tail -3 "$LOG"; fi
  sleep 3
done

echo TIMEOUT_600s
tail -80 "$LOG"
echo "--- error lines ---"
grep -inE 'error|traceback|out of memory|oom' "$LOG" | tail -30
exit 1
