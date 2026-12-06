#!/usr/bin/env bash
# WP4 步骤 2：启动 serve_api.py（断网环境）并证明 health 200
set -u
EV=/root/gov-deploy/wp4/evidence
PORT=${GOV_API_PORT:-18080}
mkdir -p "$EV" /root/gov/state

export LD_PRELOAD=/root/nonet/nonet.so          # 运行时同样掐断外部网络
export GOV_API_KEYS='{"CHANGE-ME-demo-key":{"user_id":"u-demo","roles":["clerk"],"clearance":"public","tenant_id":"t1"}}'
export GOV_DSH_PROFILE=/etc/gov/profiles/linux/cordis.patch.yml
export GOV_SUPPLY_ALLOWLIST=/etc/gov/supply/allowlist-linux.yaml
export GOV_STATE_DIR=/root/gov/state
unset http_proxy https_proxy all_proxy

cd /root/gov/app || exit 1
nohup /root/gov/venv/bin/python /root/gov/app/harness-v1/deploy/serve_api.py \
      --host 127.0.0.1 --port "$PORT" --log-level info \
      > /root/gov/state/api.log 2>&1 &
echo $! > /root/gov/state/api.pid
echo "started pid=$(cat /root/gov/state/api.pid) port=$PORT"

{
  echo "=== 启动日志 ==="
  for i in $(seq 1 40); do
    code=$(curl -s -o /dev/null -m 2 -w '%{http_code}' "http://127.0.0.1:$PORT/v1/healthz")
    if [ "$code" = "200" ]; then echo "ready after ${i} polls"; break; fi
    sleep 0.5
  done
  echo "--- say hello ---"
  echo "GET /v1/healthz  -> $(curl -s -o /dev/null -m 3 -w '%{http_code}' http://127.0.0.1:$PORT/v1/healthz)"
  echo "GET /health      -> $(curl -s -o /dev/null -m 3 -w '%{http_code}' http://127.0.0.1:$PORT/health)（本项目实际路由是 /v1/healthz）"
  echo "--- body ---"
  curl -s -m 3 http://127.0.0.1:$PORT/v1/healthz; echo
  echo "=== api.log ==="
  cat /root/gov/state/api.log
} 2>&1 | tee "$EV/07-serve-health.log"

echo "-- 断网下健康检查（显式 LD_PRELOAD）:"
LD_PRELOAD=/root/nonet/nonet.so curl -s -o /dev/null -m 3 -w 'healthz_with_nonet=%{http_code}\n' "http://127.0.0.1:$PORT/v1/healthz" | tee -a "$EV/07-serve-health.log"
