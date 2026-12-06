#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""K 臂 C（DBOS）驱动：run（崩溃）→ recover（新进程自动恢复）→ 统计。"""

from __future__ import annotations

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
WORKLOAD = HERE / "arms" / "dbos_workflow.py"
BASE = Path(os.environ.get("K_BASE", "/root/autodl-tmp/harness-k-durable"))


def _env(rd: int, mode: str, crash: bool) -> dict:
    env = dict(os.environ)
    env.update({"K_BASE": str(BASE), "K_ROUND": f"dbos-r{rd}", "K_MODE": mode})
    if crash:
        env["K_CRASH_ON_WRITE"] = "1"
    else:
        env.pop("K_CRASH_ON_WRITE", None)
    return env


def run_once(rd: int) -> dict:
    work = BASE / "runs" / f"dbos-r{rd}"
    dbdir = BASE / "dbos"
    for p in (work,):
        if p.exists():
            shutil.rmtree(p)
    for p in dbdir.glob(f"dbos-r{rd}.sqlite*"):
        p.unlink()
    work.mkdir(parents=True, exist_ok=True)
    dbdir.mkdir(parents=True, exist_ok=True)

    crash = subprocess.run(
        [PY, str(WORKLOAD)], env=_env(rd, "run", True), capture_output=True, text=True
    )
    t_crash = time.perf_counter()
    ledger = work / "ledger.ndjson"
    ledger_after_crash = len(ledger.read_text(encoding="utf-8").splitlines()) if ledger.exists() else 0

    rec = subprocess.run(
        [PY, str(WORKLOAD)], env=_env(rd, "recover", False), capture_output=True, text=True
    )
    t_done = time.perf_counter()
    done = work / "done.txt"
    ledger_final = len(ledger.read_text(encoding="utf-8").splitlines()) if ledger.exists() else 0
    return {
        "round": rd,
        "crash_returncode": crash.returncode,
        "recover_returncode": rec.returncode,
        "recover_stderr_tail": rec.stderr.strip().splitlines()[-1] if rec.stderr.strip() else "",
        "ledger_after_crash": ledger_after_crash,
        "ledger_final": ledger_final,
        "duplicate_side_effects": ledger_final - 1 if ledger_final >= 1 else -1,
        "done_marker": done.exists(),
        "recovery_wall_ms": round((t_done - t_crash) * 1000.0, 3),
    }


def main() -> int:
    rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    out = [run_once(rd) for rd in range(1, rounds + 1)]
    for rec in out:
        print(json.dumps(rec, ensure_ascii=False, sort_keys=True))
    summary = {
        "arm": "dbos",
        "rounds": rounds,
        "duplicate_side_effects_all_zero": all(r["duplicate_side_effects"] == 0 for r in out),
        "done_all": all(r["done_marker"] for r in out),
        "recovery_wall_ms_median": round(statistics.median([r["recovery_wall_ms"] for r in out]), 3),
        "recovery_wall_ms_max": round(max(r["recovery_wall_ms"] for r in out), 3),
    }
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / "armC-dbos.json").write_text(
        json.dumps({"rounds": out, "summary": summary}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
