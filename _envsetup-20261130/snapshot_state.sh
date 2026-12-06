#!/bin/bash
# snapshot_state.sh - one-shot state capture for the final report
E=/root/autodl-tmp/evidence
mkdir -p "$E"
OUT="$E/install-status.txt"
{
echo "# Install / service state snapshot"
echo "timestamp: $(date -Is)"
echo
echo "== container =="
hostname; cat /etc/os-release | head -2; uname -r
echo
echo "== conda env =="
/root/miniconda3/envs/vllm/bin/python -V 2>&1
du -sh /root/miniconda3/envs/vllm 2>/dev/null
du -sh /root/miniconda3/envs/vllm/lib/python3.12/site-packages 2>/dev/null
echo
echo "== installed (grep) =="
/root/miniconda3/envs/vllm/bin/python -m pip list 2>/dev/null | grep -iE 'torch|vllm|transformers|triton|flashinfer' || echo "none of torch/vllm/transformers installed"
echo
echo "== import probe =="
/root/miniconda3/envs/vllm/bin/python - <<'EOF' 2>&1
for m in ("torch","vllm","transformers"):
    try:
        mod=__import__(m); print(m, getattr(mod,"__version__","?"))
    except Exception as e:
        print(m, "MISSING", type(e).__name__, str(e)[:100])
EOF
echo
echo "== uv process =="
pgrep -af 'uv pip install' || echo "no uv running"
echo
echo "== uv cache =="
du -sh /root/.cache/uv 2>/dev/null
echo
echo "== uv_final.log tail =="
tail -25 /root/autodl-tmp/logs/uv_final.log 2>/dev/null
echo
echo "== engine =="
pgrep -af 'vllm.entrypoints' || echo "engine not running"
curl -s -o /dev/null -w 'health_http=%{http_code}\n' --max-time 4 http://127.0.0.1:6017/health 2>/dev/null || echo "health unreachable"
echo
echo "== model =="
du -sh /root/autodl-tmp/models/Qwen3-30B-A3B-2507-AWQ 2>/dev/null
ls /root/autodl-tmp/models/Qwen3-30B-A3B-2507-AWQ 2>/dev/null | wc -l
echo
echo "== start_moe.sh =="
md5sum /root/autodl-tmp/scripts/start_moe.sh 2>/dev/null
wc -c /root/autodl-tmp/scripts/start_moe.sh 2>/dev/null
echo
echo "== disk =="
df -h /
df -h /root/autodl-tmp
echo
echo "== gpu =="
nvidia-smi --query-gpu=name,memory.total,memory.used,driver_version --format=csv
} > "$OUT" 2>&1
cat "$OUT"
