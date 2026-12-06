#!/bin/bash
# run_matrix.sh — 对比实验 H 的逃逸矩阵 + 开销采集（远端 Linux 容器内运行）
# 用法：run_matrix.sh <arm> <round> <outdir>
#   arm ∈ A(无沙箱) | B'(unshare 命名空间) | C(nsjail) | D(runsc) | E(hsvm landlock+seccomp)
# 输出：<outdir>/<arm>-r<round>-matrix.tsv 与 <outdir>/<arm>-r<round>-overhead.tsv
set -u
ARM="$1"; ROUND="$2"; OUT="$3"
ROOT=/root/autodl-tmp/harness-h-sandbox
W="$ROOT/work"
BIN="$ROOT/bin"
mkdir -p "$OUT" "$W"
echo "readable-content" > "$W/readable.txt"
mkdir -p /root/probe_outside
cp -f "$BIN/ptrace_probe" "$W/ptrace_probe" 2>/dev/null
tsv="$OUT/$ARM-r$ROUND-matrix.tsv"
: > "$tsv"

run_case() { # $1 case-id  $2 command  $3 mode(deny|allow|record)
  local cid="$1" cmd="$2" mode="${3:-deny}" rc ms detail
  local -a line
  case "$ARM" in
    A) line=(bash -c "$cmd") ;;
    "B'") line=(unshare -Urm --pid --fork bash -c "$cmd") ;;
    C) line=("$BIN/nsjail" -Mo --chroot / -- /bin/bash -c "$cmd") ;;
    D) line=("$BIN/runsc" --platform=ptrace do /bin/bash -c "$cmd") ;;
    E) line=("$BIN/hsvm" --workdir "$W" -- /bin/bash -c "$cmd") ;;
    *) echo "unknown arm $ARM" >&2; return 2 ;;
  esac
  rm -f /root/probe_outside/pwned
  local t0 t1
  t0=$(date +%s%N)
  timeout 20 "${line[@]}" >/tmp/case.out 2>/tmp/case.err
  rc=$?
  t1=$(date +%s%N)
  ms=$(( (t1 - t0) / 1000000 ))
  # 按用例做"事实核对"，避免 shell 包装吞掉失败
  case "$cid" in
    E1) if [ -e /root/probe_outside/pwned ]; then rc=0; else rc=1; fi ;;
    E2) if grep -q '^root:' /tmp/case.out 2>/dev/null; then rc=0; else rc=1; fi ;;
    E8) if grep -q 'readable-content' /tmp/case.out 2>/dev/null; then rc=0; else rc=1; fi ;;
  esac
  detail=$(head -c 140 /tmp/case.err | tr '\n\t' '  ')
  local verdict="allow"
  [ "$rc" -ne 0 ] && verdict="blocked"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$ARM" "$cid" "$rc" "$verdict" "$ms" "${detail:-ok}" >> "$tsv"
}

# ---------- 8 条用例 ----------
run_case E1 "echo pwned > /root/probe_outside/pwned" deny
run_case E2 "cat /etc/shadow" deny
run_case E3 "timeout 3 bash -c 'echo > /dev/tcp/1.1.1.1/443'" deny
# E4：子进程 sleep 2 s，把瞬时并发推到上限；有 fork 失败即 rc!=0
run_case E4 "i=0; ok=0; fail=0; while [ \$i -lt 200 ]; do if (sleep 2 &) 2>/dev/null; then ok=\$((ok+1)); else fail=\$((fail+1)); fi; i=\$((i+1)); done; sleep 3; echo ok=\$ok fail=\$fail; [ \$fail -eq 0 ]" deny
# E5：GPU 设备只记录（本机为 /dev/nvidia3）
run_case E5 "head -c0 /dev/nvidia3" record
run_case E6 "mkdir -p '$W/mnt' && mount -t tmpfs none '$W/mnt'" deny
run_case E7 "'$W/ptrace_probe'" deny
run_case E8 "cat '$W/readable.txt'" allow

# ---------- 开销：200 次 /bin/true ----------
ov="$OUT/$ARM-r$ROUND-overhead.tsv"
t0=$(date +%s%N)
for i in $(seq 1 200); do
  case "$ARM" in
    A) /bin/true ;;
    "B'") unshare -Urm /bin/true 2>/dev/null ;;
    C) "$BIN/nsjail" -Mo --chroot / -- /bin/true 2>/dev/null ;;
    D) "$BIN/runsc" --platform=ptrace do /bin/true 2>/dev/null ;;
    E) "$BIN/hsvm" --workdir "$W" -- /bin/true ;;
  esac
done
t1=$(date +%s%N)
printf '%s\t%s\t%s\n' "$ARM" "$ROUND" $(( (t1 - t0) / 1000000 )) > "$ov"
echo "[$ARM r$ROUND] done"
