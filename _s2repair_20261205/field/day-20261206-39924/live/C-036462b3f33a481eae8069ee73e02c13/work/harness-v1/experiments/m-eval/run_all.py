#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""汇总四臂结果 → results/results.json + 报告表格（供 report.md 引用）。"""

from __future__ import annotations

import hashlib
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXP = HERE                                   # run_all.py 直接在 m-eval/ 下
ROOT = EXP.parents[2]
RESULTS = EXP / "results"

ARMS = {
    "selfmade": "arm-selfmade.json",
    "inspect_ai": "arm-inspect.json",
    "deepeval": "arm-deepeval.json",
    "promptfoo": "arm-promptfoo.json",
}


def sha(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def loc(path: Path) -> int:
    return sum(1 for _ in path.read_text(encoding="utf-8", errors="replace").splitlines())


def timing(name: str, script: str, rounds: int = 3) -> dict:
    py = ROOT / "harness-v1" / "experiments" / "m-eval" / ".venv" / "Scripts" / "python.exe"
    if name == "selfmade":
        exe = ["python", script]
    elif name == "deepeval":
        exe = [str(EXP / ".venv-deepeval" / "Scripts" / "python.exe"), script]
    elif name == "inspect_ai":
        exe = [str(EXP / ".venv-inspect" / "Scripts" / "python.exe"), script]
    else:
        return {"rounds_ms": [], "median_ms": None, "source": "measured by caller"}
    times = []
    for _ in range(rounds):
        t0 = time.perf_counter()
        subprocess.run(exe, cwd=str(EXP), capture_output=True)
        times.append(round((time.perf_counter() - t0) * 1000))
    return {"rounds_ms": times, "median_ms": statistics.median(times)}


def load(name: str) -> dict:
    path = RESULTS / ARMS[name]
    return json.loads(path.read_text(encoding="utf-8-sig"))


def main() -> int:
    out = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "inputs": {
            "perfect": {"sha256": sha(EXP / "data" / "perfect.raw.jsonl"), "records": 110},
            "flawed": {"sha256": sha(EXP / "data" / "flawed.raw.jsonl"), "records": 110},
        },
        "arms": {},
    }
    arm_files = {
        "selfmade": EXP / "arms" / "selfmade.py",
        "inspect_ai": EXP / "arms" / "inspect_arm.py",
        "deepeval": EXP / "arms" / "deepeval_arm.py",
        "promptfoo": EXP / "arms" / "pf_build_config.py",
    }
    for name, rel in ARMS.items():
        data = load(name)
        entry = {
            "checks": data.get("checks", {}),
            "arm_loc": loc(arm_files[name]),
            "artifact": str(RESULTS / rel),
        }
        if name == "selfmade":
            entry["results"] = {
                "perfect_pass": sum(s["passed"] for s in data["perfect"]["by_scenario"].values()),
                "flawed_pass": sum(s["passed"] for s in data["flawed"]["by_scenario"].values()),
            }
            entry["timing"] = timing("selfmade", str(arm_files["selfmade"]))
        elif name == "inspect_ai":
            entry["results"] = {l["task"]: {"status": l["status"], "samples": l["samples"], "metrics": l["metrics"]} for l in data["logs"]}
            rp = RESULTS / "inspect-rounds.json"
            entry["timing"] = json.loads(rp.read_text(encoding="utf-8-sig")) if rp.exists() else {}
        elif name == "deepeval":
            entry["results"] = data["deterministic"]
            entry["judge"] = {"agreement": data["judge"]["agreement"], "n": data["judge"]["n"]}
            entry["agentic_metrics_available"] = data["agentic_metrics_available"]
            entry["timing"] = timing("deepeval", str(arm_files["deepeval"]))
        elif name == "promptfoo":
            pf = json.loads((RESULTS / "arm-promptfoo.json").read_text(encoding="utf-8-sig"))["results"]["results"]
            per = {}
            for r in pf:
                k = (r["vars"]["set"], r["vars"]["scenario"])
                per.setdefault(k, {"n": 0, "pass": 0})
                per[k]["n"] += 1
                per[k]["pass"] += 1 if r.get("success") else 0
            entry["results"] = {f"{k[0]}/{k[1]}": v for k, v in sorted(per.items())}
            checks_file = RESULTS / "arm-promptfoo-checks.json"
            if checks_file.exists():
                extra = json.loads(checks_file.read_text(encoding="utf-8-sig"))
                entry["checks"] = extra["checks"]
                entry["comparison_with_selfmade"] = extra["comparison_with_selfmade"]
            rp = RESULTS / "promptfoo-rounds.json"
            entry["timing"] = json.loads(rp.read_text(encoding="utf-8-sig")) if rp.exists() else {}
        out["arms"][name] = entry
    (RESULTS / "results.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: {"loc": v["arm_loc"], "checks": v["checks"], "timing": v.get("timing", {})} for k, v in out["arms"].items()}, ensure_ascii=False, indent=2)[:4000])
    return 0


if __name__ == "__main__":
    sys.exit(main())
