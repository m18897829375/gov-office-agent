# -*- coding: utf-8 -*-
"""轮询 GPU 引擎 health，就绪后跑 v5 全量 71 条 + live 断言。

- 每 30 s 打一次 http://127.0.0.1:6017/health，最多 60 分钟
- 就绪 → python run_agent_eval_v5.py --engine dsh --overwrite
        → python assert_v5.py --live
- 未就绪 → 打印 ENGINE_NOT_READY_AFTER_60MIN（不伪造任何结果）
日志：_e197_v5/live/poll.log（stdout 直接由 job 收集，同时落盘）
"""
import json
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

DIR = Path(__file__).resolve().parent.parent
OUT = DIR / "_e197_v5" / "live"
OUT.mkdir(parents=True, exist_ok=True)
HEALTH = "http://127.0.0.1:6017/health"
ENDPOINT = "http://127.0.0.1:6017/v1/chat/completions"
MODEL = "moe-a3b"
LOG = OUT / "poll.log"
POLL_S, MAX_MIN = 30, 60


def log(msg: str) -> None:
    line = f"[{datetime.now().isoformat(timespec='seconds')}] {msg}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def health_ok() -> tuple:
    try:
        with urllib.request.urlopen(HEALTH, timeout=5) as r:
            body = r.read(300).decode("utf-8", "replace")
            return (200 <= r.status < 300), f"status={r.status} {body[:120]}"
    except Exception as exc:  # noqa: BLE001
        return False, f"DOWN {type(exc).__name__}"


def endpoint_serving() -> tuple:
    """health 通 ≠ 模型可服务：发一个 8 token 的最小 chat 请求探活。"""
    payload = {"model": MODEL, "messages": [{"role": "user", "content": "ping"}],
               "max_tokens": 8, "temperature": 0}
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(ENDPOINT, data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            r.read(200)
            return (200 <= r.status < 300), f"status={r.status}"
    except Exception as exc:  # noqa: BLE001
        return False, f"NOT_SERVING {type(exc).__name__}: {str(exc)[:80]}"


def main() -> int:
    LOG.write_text("", encoding="utf-8")
    deadline = time.time() + MAX_MIN * 60
    attempt = 0
    ready = False
    while time.time() < deadline:
        attempt += 1
        ok, detail = health_ok()
        log(f"poll#{attempt} health {'UP' if ok else 'DOWN'} {detail}")
        if ok:
            ready = True
            break
        time.sleep(POLL_S)

    if ready:
        # health 通后再等模型真正可服务（最多 12×15s ≈ 3 分钟）
        for i in range(1, 13):
            ok, detail = endpoint_serving()
            log(f"smoke#{i} endpoint {'SERVING' if ok else 'NOT_SERVING'} {detail}")
            if ok:
                ready = True
                break
            time.sleep(15)
        else:
            log("HEALTH_UP_BUT_ENDPOINT_NOT_SERVING：引擎进程在但模型未就绪，按未就绪处理")
            ready = False

    if not ready:
        log(f"ENGINE_NOT_READY_AFTER_{MAX_MIN}MIN（{attempt} 次轮询全部失败）")
        return 3

    log("ENGINE_READY -> run_agent_eval_v5 --engine dsh")
    t0 = time.time()
    r1 = subprocess.run([sys.executable, "run_agent_eval_v5.py", "--engine", "dsh",
                         "--overwrite"], cwd=str(DIR), text=True, encoding="utf-8",
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    (OUT / "run_stdout.txt").write_text(r1.stdout or "", encoding="utf-8")
    runner_s = round(time.time() - t0, 1)
    log(f"runner exit={r1.returncode} elapsed={runner_s}s")

    log("assert_v5 --live")
    r2 = subprocess.run([sys.executable, "assert_v5.py", "--live"], cwd=str(DIR),
                        text=True, encoding="utf-8",
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    (OUT / "assert_live_stdout.txt").write_text(r2.stdout or "", encoding="utf-8")
    log(f"assert exit={r2.returncode}")
    (OUT / "pipeline.json").write_text(json.dumps(
        {"runner_exit": r1.returncode, "assert_exit": r2.returncode,
         "runner_seconds": runner_s}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    return 0 if r2.returncode == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
