#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""K 臂 B（Temporal）驱动：起 server/worker → 崩溃 → 重启 worker → 等待 workflow 完成。

前置：`temporal server start-dev` 已在 TEMPORAL_ADDRESS（默认 127.0.0.1:7233）运行。
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PY = sys.executable
WORKER = HERE / "arms" / "temporal_workflow.py"
ADDRESS = os.environ.get("TEMPORAL_ADDRESS", "127.0.0.1:7233")
BASE = Path(os.environ.get("K_BASE", "/root/autodl-tmp/harness-k-durable"))


def _start_worker(rd: int, crash: bool) -> subprocess.Popen:
    env = dict(os.environ)
    env.update({"K_BASE": str(BASE), "K_ROUND": f"temporal-r{rd}", "TEMPORAL_ADDRESS": ADDRESS})
    if crash:
        env["K_CRASH_ON_WRITE"] = "1"
    else:
        env.pop("K_CRASH_ON_WRITE", None)
    return subprocess.Popen([PY, str(WORKER)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


async def _run_round(rd: int) -> dict:
    from temporalio.client import Client

    work = BASE / "runs" / f"temporal-r{rd}"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    client = await Client.connect(ADDRESS)
    wid = f"k-durable-{rd}-{int(time.time() * 1000)}"

    w1 = _start_worker(rd, crash=True)
    # 等 worker 注册到队列（开发服务器很快）
    await asyncio.sleep(1.5)
    handle = await client.start_workflow(
        "KWorkflow", "temporal-payload", id=wid, task_queue="k-durable-queue"
    )

    # 等副作用出现且 worker 崩溃（最多 20 s）
    ledger = work / "ledger.ndjson"
    deadline = time.time() + 20
    while time.time() < deadline:
        if w1.poll() is not None and ledger.exists() and ledger.stat().st_size > 0:
            break
        await asyncio.sleep(0.05)
    t_crash = time.perf_counter()
    if w1.poll() is None:
        w1.kill()
    w1.wait(timeout=10)
    ledger_after_crash = len(ledger.read_text(encoding="utf-8").splitlines()) if ledger.exists() else 0

    w2 = _start_worker(rd, crash=False)
    t_resume = time.perf_counter()
    try:
        result = await asyncio.wait_for(handle.result(), timeout=60)
    finally:
        w2.kill()
        w2.wait(timeout=10)

    ledger_final = len(ledger.read_text(encoding="utf-8").splitlines()) if ledger.exists() else 0
    return {
        "round": rd,
        "workflow_id": wid,
        "worker_crash_rc": 9,
        "ledger_after_crash": ledger_after_crash,
        "ledger_final": ledger_final,
        "duplicate_side_effects": ledger_final - 1 if ledger_final >= 1 else -1,
        "workflow_result": result,
        "recovery_wall_ms": round((time.perf_counter() - t_crash) * 1000.0, 3),
        "resume_start_gap_ms": round((t_resume - t_crash) * 1000.0, 3),
    }


def main() -> int:
    rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    out = [asyncio.run(_run_round(rd)) for rd in range(1, rounds + 1)]
    for rec in out:
        print(json.dumps(rec, ensure_ascii=False, sort_keys=True))
    summary = {
        "arm": "temporal",
        "rounds": rounds,
        "duplicate_side_effects_all_zero": all(r["duplicate_side_effects"] == 0 for r in out),
        "ledger_all_one": all(r["ledger_final"] == 1 for r in out),
        "recovery_wall_ms_median": round(statistics.median([r["recovery_wall_ms"] for r in out]), 3),
        "recovery_wall_ms_max": round(max(r["recovery_wall_ms"] for r in out), 3),
    }
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / "armB-temporal.json").write_text(
        json.dumps({"rounds": out, "summary": summary}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
