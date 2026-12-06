#!/usr/bin/env bash
# kill_test.sh —— 崩溃自拉起证据采集（3 次独立 kill，每次间隔留出 watchdog 观测窗口）
#
# 度量口径：t0 = kill -9 发出时刻；t1 = 新 PID 出现且 /v1/healthz 返回 200 的时刻。
set -u
EV=${EV:-/root/gov-deploy/wp4/evidence}
PORT=${GOV_API_PORT:-18080}
PIDF=/root/gov/state/api.pid
mkdir -p "$EV"
LOG="$EV/10-watchdog-kill-x3.log"
: > "$LOG"

ts_ms() { date +%s%3N; }
iso() { date -Iseconds; }

wd=$(pgrep -xf 'bash gov-watchdog.sh' | head -1)
{
  echo "=== 崩溃自拉起演练 $(iso) ==="
  echo "host=$(hostname) port=$PORT watchdog_pid=${wd:-unknown} interval=${GOV_WATCH_INTERVAL:-3}s"
  echo "watchdog.log 起始: $(wc -l < /root/gov/state/watchdog.log) 行"
} | tee -a "$LOG"

for round in 1 2 3; do
  OLD=$(cat "$PIDF" 2>/dev/null || echo "")
  CODE0=$(curl -s -o /dev/null -m 2 -w '%{http_code}' "http://127.0.0.1:$PORT/v1/healthz")
  T0=$(ts_ms)
  HUMAN0=$(iso)
  kill -9 "$OLD" 2>/dev/null
  sleep 0.2
  CODEK=$(curl -s -o /dev/null -m 1 -w '%{http_code}' "http://127.0.0.1:$PORT/v1/healthz")
  echo "" | tee -a "$LOG"
  echo "--- round $round ---" | tee -a "$LOG"
  echo "before: pid=$OLD healthz=$CODE0 alive=$(ps -p "$OLD" >/dev/null 2>&1 && echo yes || echo no)" | tee -a "$LOG"
  echo "kill -9 $OLD at $HUMAN0 (t0_ms=$T0); 0.2s 后 healthz=$CODEK" | tee -a "$LOG"

  REC=""
  for i in $(seq 1 400); do
    NEW=$(cat "$PIDF" 2>/dev/null || echo "")
    CODE=$(curl -s -o /dev/null -m 1 -w '%{http_code}' "http://127.0.0.1:$PORT/v1/healthz")
    if [ "$CODE" = "200" ] && [ -n "$NEW" ] && [ "$NEW" != "$OLD" ]; then
      T1=$(ts_ms); REC=$((T1 - T0))
      echo "recovered: new_pid=$NEW healthz=200 at $(iso) (t1_ms=$T1)" | tee -a "$LOG"
      echo "RECOVERY_MS=$REC" | tee -a "$LOG"
      break
    fi
    sleep 0.2
  done
  [ -n "$REC" ] || echo "NOT RECOVERED within 80s" | tee -a "$LOG"
  # 留出窗口，让 watchdog 退出"重启后 10s 盲等"的阶段，再做下一轮
  sleep 12
done

{
  echo
  echo "=== watchdog.log（全程）==="
  cat /root/gov/state/watchdog.log
  echo
  echo "=== 当前进程 ==="
  ps -eo pid,ppid,etimes,cmd | grep -E 'gov-watchdog|serve_api' | grep -v grep
  echo "healthz=$(curl -s -o /dev/null -m 2 -w '%{http_code}' "http://127.0.0.1:$PORT/v1/healthz")"
} | tee -a "$LOG"

cp "$LOG" "$EV/09-watchdog-kill-test.log" 2>/dev/null || true
