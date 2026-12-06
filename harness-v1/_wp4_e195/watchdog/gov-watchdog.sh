#!/usr/bin/env bash
# gov-watchdog.sh —— 无 systemd 环境下的进程看护（自拉起）实跑件
#
# 与 systemd 的对应关系：
#   systemd: Restart=always + RestartSec=3 + ExecStart=serve_api.py
#   本脚本:  每 ${GOV_WATCH_INTERVAL}s 探 /v1/healthz；非 200 → 按 pid 文件重启，退避 1s
#
# 安全纪律：**只 kill pid 文件里记的进程**，绝不用 pkill/killall（同机会话里有别的
# 引擎任务在跑，按名字杀会误伤）。
set -u

PORT=${GOV_API_PORT:-18080}
ROOT=${GOV_ROOT:-/root/gov}
PIDF="$ROOT/state/api.pid"
LOG="$ROOT/state/watchdog.log"
INTERVAL=${GOV_WATCH_INTERVAL:-3}
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

mkdir -p "$ROOT/state"
export LD_PRELOAD=/root/nonet/nonet.so        # 运行时同样拒绝外部网络
export GOV_API_KEYS=${GOV_API_KEYS:-'{"CHANGE-ME-demo-key":{"user_id":"u-demo","roles":["clerk"],"clearance":"public","tenant_id":"t1"}}'}
export GOV_DSH_PROFILE=${GOV_DSH_PROFILE:-/etc/gov/profiles/linux/cordis.patch.yml}
export GOV_SUPPLY_ALLOWLIST=${GOV_SUPPLY_ALLOWLIST:-/etc/gov/supply/allowlist-linux.yaml}
export GOV_STATE_DIR="$ROOT/state"
unset http_proxy https_proxy all_proxy

log() { echo "$(date -Iseconds) $*" >> "$LOG"; }

healthy() {
  [ "$(curl -s -o /dev/null -m 2 -w '%{http_code}' "http://127.0.0.1:$PORT/v1/healthz")" = "200" ]
}

alive() { [ -n "${1:-}" ] && kill -0 "$1" 2>/dev/null; }

start_api() {
  cd "$ROOT/app" || return 1
  nohup "$ROOT/venv/bin/python" "$ROOT/app/harness-v1/deploy/serve_api.py" \
        --host 127.0.0.1 --port "$PORT" --log-level info \
        >> "$ROOT/state/api.log" 2>&1 &
  echo $! > "$PIDF"
  log "START pid=$(cat "$PIDF") port=$PORT"
}

log "WATCHDOG start pid=$$ interval=${INTERVAL}s port=$PORT"
if ! healthy; then
  old=$(cat "$PIDF" 2>/dev/null || true)
  if alive "$old"; then log "api pid=$old alive but unhealthy, restarting"; else log "api down (pid=${old:-none})"; fi
  start_api
fi

while true; do
  if ! healthy; then
    old=$(cat "$PIDF" 2>/dev/null || true)
    log "HEALTH FAIL pid=${old:-none} -> restart"
    if alive "$old"; then
      kill -TERM "$old" 2>/dev/null
      for _ in 1 2 3 4 5; do alive "$old" || break; sleep 0.2; done
      alive "$old" && kill -9 "$old" 2>/dev/null
    fi
    start_api
    for _ in $(seq 1 40); do healthy && break; sleep 0.25; done
    log "RECOVERED healthz=$([ "$(curl -s -o /dev/null -m 2 -w '%{http_code}' "http://127.0.0.1:$PORT/v1/healthz")" = 200 ] && echo 200 || echo fail) pid=$(cat "$PIDF" 2>/dev/null)"
  fi
  sleep "$INTERVAL"
done
