#!/bin/bash
/root/miniconda3/envs/vllm/bin/python - <<'PY'
import torch, vllm, transformers
print("torch", torch.__version__, "cuda", torch.version.cuda, "vllm", vllm.__version__, "transformers", transformers.__version__)
PY
echo "--- jit branch ---"
grep -m2 -E "JIT_TOOLCHAIN|cu13-fallback|JIT" /root/autodl-tmp/logs/start_moe_20261205.log 2>/dev/null | head -3
echo "--- errors in engine log ---"
grep -ciE "error|traceback|out of memory|oom" /root/autodl-tmp/logs/moe_6017.log
echo "--- flags count ---"
PID=$(pgrep -f "vllm.entrypoints" | head -1)
tr '\0' '\n' < /proc/$PID/cmdline | grep -c '^--'
echo "--- pip check ---"
/root/miniconda3/envs/vllm/bin/python -m pip check
