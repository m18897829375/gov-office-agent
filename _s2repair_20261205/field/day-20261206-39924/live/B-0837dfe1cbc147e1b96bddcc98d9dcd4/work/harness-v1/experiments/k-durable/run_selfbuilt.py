#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""K 臂 A（自研 journal）驱动：newtask → 崩溃 → 恢复，3 轮取中位数。"""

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
ARM = HERE / "arms" / "selfbuilt_arm.py"
ENV = dict(os.environ)


def _call(*args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([PY, str(ARM), *args], env=env or ENV, capture_output=True, text=True)


def run_once(rd: int, base: Path) -> dict:
    root = base / f"armA-r{rd}"
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)

    boot = _call("newtask", "--root", str(root))
    if boot.returncode != 0:
        raise RuntimeError(f"newtask failed: {boot.stderr[-500:]}")
    task = json.loads(boot.stdout.strip().splitlines()[-1])["task"]

    crash = _call("crash", "--root", str(root), "--task", task)
    t_crash_exit = time.perf_counter()

    t_resume_start = time.perf_counter()
    resume = _call("resume", "--root", str(root), "--task", task)
    t_resume_end = time.perf_counter()
    if resume.returncode != 0:
        raise RuntimeError(f"resume failed: {resume.stderr[-800:]}")
    payload = json.loads(resume.stdout.strip().splitlines()[-1])
    return {
        "round": rd,
        "child_returncode": crash.returncode,
        "pending_before_resume": payload["pending_before_resume"],
        "resumed": payload["resumed"],
        "step3_ok": payload["step3"]["ok"],
        "effect_count_final": payload["effect_count"],
        "duplicate_side_effects": payload["duplicate_side_effects"],
        "audit_chain_ok": payload["audit_chain_ok"],
        "resume_wall_ms": round((t_resume_end - t_crash_exit) * 1000.0, 3),
        "resume_start_gap_ms": round((t_resume_start - t_crash_exit) * 1000.0, 3),
        "resume_internal_ms": payload["resume_internal_ms"],
    }


def main() -> int:
    rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    base = ROOT / "runs"
    base.mkdir(parents=True, exist_ok=True)
    out = [run_once(rd, base) for rd in range(1, rounds + 1)]
    for rec in out:
        print(json.dumps(rec, ensure_ascii=False, sort_keys=True))
    summary = {
        "arm": "selfbuilt",
        "rounds": rounds,
        "child_crashed_all": all(r["child_returncode"] == 9 for r in out),
        "duplicate_side_effects_all_zero": all(r["duplicate_side_effects"] == 0 for r in out),
        "effect_count_all_one": all(r["effect_count_final"] == 1 for r in out),
        "step3_ok_all": all(r["step3_ok"] for r in out),
        "audit_chain_ok_all": all(r["audit_chain_ok"] for r in out),
        "resume_wall_ms_median": round(statistics.median([r["resume_wall_ms"] for r in out]), 3),
        "resume_wall_ms_max": round(max(r["resume_wall_ms"] for r in out), 3),
    }
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / "armA-selfbuilt.json").write_text(
        json.dumps({"rounds": out, "summary": summary}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
