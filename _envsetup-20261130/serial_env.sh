#!/bin/bash
# serial_env.sh - ONE installer at a time (no concurrent package managers on the same env).
# Step A: stop every package-manager process touching /root/miniconda3/envs/vllm.
# Step B: report what is already installed.
set -u
echo "=== A. running package managers before ==="
ps -eo pid,etime,cmd | grep -E 'pip install|uv pip|uv_install|pip_install2|get_wheels' | grep -v grep || echo none
for p in $(ps -eo pid,cmd | grep -E 'pip install|uv pip install' | grep -v grep | awk '{print $1}'); do
  kill -9 "$p" 2>/dev/null && echo "killed $p"
done
for p in $(ps -eo pid,cmd | grep -E 'uv_install\.sh|pip_install2\.sh|get_wheels\.py' | grep -v grep | awk '{print $1}'); do
  kill -9 "$p" 2>/dev/null && echo "killed wrapper $p"
done
sleep 2
echo
echo "=== B. nothing left? ==="
ps -eo pid,cmd | grep -E 'pip install|uv pip|install_env|uv_install|pip_install2' | grep -v grep || echo "CLEAN"
echo
echo "=== C. installed so far ==="
/root/miniconda3/envs/vllm/bin/python -m pip list 2>/dev/null | grep -iE 'torch|vllm|transformers|triton|flashinfer|compressed|numpy|cuda|nvidia' || echo "nothing relevant"
echo
echo "=== D. import probe ==="
/root/miniconda3/envs/vllm/bin/python - <<'EOF'
for m in ("torch","vllm","transformers"):
    try:
        mod = __import__(m)
        print(m, getattr(mod,"__version__","?"))
    except Exception as e:
        print(m, "MISSING", type(e).__name__, str(e)[:120])
EOF
echo
echo "=== E. pip check ==="
/root/miniconda3/envs/vllm/bin/python -m pip check 2>&1 | head -20
