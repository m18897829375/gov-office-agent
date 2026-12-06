#!/bin/bash
# evidence.sh - WP0 step 6: cmdline flag-by-flag, KV pool + multiplier, kernel routing
LOG=/root/autodl-tmp/logs/moe_6017.log
PIDF=/root/autodl-tmp/scripts/moe_6017.pid
PID=$(pgrep -f 'vllm.entrypoints.openai.api_server' | head -1)
[ -z "$PID" ] && PID=$(cat "$PIDF" 2>/dev/null)
echo "PID=$PID"
echo "CMD_FROM_PIDF=$(cat $PIDF 2>/dev/null)"
echo "STARTED_AT_LOG=$(grep -a 'STARTED_AT' $LOG | head -1)"

echo
echo "=== /proc/$PID/cmdline (NUL -> newline, one arg per line) ==="
tr '\0' '\n' < /proc/$PID/cmdline | nl -ba
echo
echo "=== flag-by-flag assertions ==="
PYBIN=/root/miniconda3/envs/vllm/bin/python
[ -x "$PYBIN" ] || PYBIN=/root/miniconda3/bin/python3
"$PYBIN" - "$PID" <<'PYEOF'
import sys
pid = sys.argv[1]
args = open("/proc/%s/cmdline" % pid, "rb").read().decode().split("\0")
args = [a for a in args if a]
val = {}
i = 0
while i < len(args):
    a = args[i]
    if a.startswith("--"):
        if i + 1 < len(args) and not args[i+1].startswith("--"):
            val[a] = args[i+1]; i += 2
        else:
            val[a] = "<bare>"; i += 1
    else:
        i += 1
print("argc=%d  flags=%d" % (len(args), len(val)))
for k in sorted(val):
    print("  %-32s = %s" % (k, val[k]))

positive = [
    ("--served-model-name", "moe-a3b"),
    ("--port", "6017"),
    ("--max-model-len", "65536"),
    ("--max-num-seqs", "16"),
    ("--max-num-batched-tokens", "8192"),
    ("--gpu-memory-utilization", "0.92"),
    ("--enable-prefix-caching", "<bare>"),
    ("--enable-chunked-prefill", "<bare>"),
    ("--tool-call-parser", "hermes"),
    ("--scheduling-policy", "priority"),
    ("--model", "/root/autodl-tmp/models/Qwen3-30B-A3B-2507-AWQ"),
    ("--host", "0.0.0.0"),
    ("--enable-auto-tool-choice", "<bare>"),
    ("--trust-remote-code", "<bare>"),
]
negatives = ["--enforce-eager", "--no-enable-prefix-caching", "--no-enable-chunked-prefill",
             "--block-size", "--kv-transfer-config", "--disable-log-stats"]
print()
print("== POSITIVE (must be present with exact value) ==")
allok = True
for k, want in positive:
    got = val.get(k)
    ok = (got == want)
    allok &= ok
    print("  %-30s want=%-58s got=%-58s %s" % (k, want, got, "PASS" if ok else "FAIL"))
print()
print("== NEGATIVE (must be absent) ==")
for k in negatives:
    got = val.get(k)
    ok = (got is None)
    allok &= ok
    print("  %-30s %-58s %s" % (k, "absent" if got is None else "PRESENT=" + str(got), "PASS" if ok else "FAIL"))
print()
print("== value-level cross checks ==")
checks = [
    ("no value '20' for --max-num-seqs", val.get("--max-num-seqs") != "20"),
    ("no value '8' for --max-num-seqs", val.get("--max-num-seqs") != "8"),
    ("scheduling policy is not fcfs", val.get("--scheduling-policy") != "fcfs"),
    ("gpu-memory-utilization is 0.92 not 0.9", val.get("--gpu-memory-utilization") == "0.92"),
]
for name, ok in checks:
    allok &= ok
    print("  %-52s %s" % (name, "PASS" if ok else "FAIL"))
print()
print("OVERALL=%s" % ("PASS" if allok else "FAIL"))
PYEOF

echo
echo "=== KV pool / multiplier (startup log) ==="
grep -anE 'KV cache|kv_cache|maximum concurrency|GPU KV cache size' "$LOG" | tail -20
echo
echo "=== kernel routing lines ==="
grep -anE 'Initializing a V[0-9] LLM engine|attention backend|Attention backend|Using .* backend|FLASH_ATTN|FlashAttention|Marlin|MARLIN|marlin|FlashInfer|flashinfer|sampling|Sampler|MoE|expert' "$LOG" | tail -40
echo
echo "=== engine init timing ==="
grep -anE 'init engine|took .* s|compilation|Loading weights|graph capture|cudagraph' "$LOG" | tail -20
echo
echo "=== error scan ==="
echo "error_hits=$(grep -icE 'error|traceback|out of memory|oom' $LOG)"
echo
echo "=== log size ==="
wc -l "$LOG"
echo
echo "=== nvidia-smi (during service) ==="
nvidia-smi
echo
echo "=== health / models ==="
curl -s -o /dev/null -w 'health_http=%{http_code}\n' http://127.0.0.1:6017/health
curl -s http://127.0.0.1:6017/v1/models
echo
