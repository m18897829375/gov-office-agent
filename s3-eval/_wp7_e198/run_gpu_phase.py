# -*- coding: utf-8 -*-
"""WP7：GPU 段编排器 —— 等 6017 就绪 → 跑答案 → 项目评分器 → 双口径 → 报告。

用法：
  python _wp7_e198/run_gpu_phase.py --wait 1800
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

OUT = Path(__file__).resolve().parent
S3 = OUT.parent
E = OUT / "eval-100"
HEALTH = "http://127.0.0.1:6017/health"


def log(msg: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with (OUT / "gpu-phase.log").open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def healthy() -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(HEALTH, timeout=6) as r:
            return r.status == 200, r.read()[:200].decode("utf-8", "ignore")
    except Exception as exc:  # noqa: BLE001
        return False, repr(exc)[:120]


def run(cmd: list[str], name: str, timeout: int = 3600) -> int:
    log(f"▶ {name}: {' '.join(cmd)}")
    t0 = time.time()
    p = subprocess.run(cmd, cwd=str(S3), capture_output=True, text=True, timeout=timeout)
    log(f"◀ {name} rc={p.returncode} {time.time() - t0:.1f}s")
    tail = (p.stdout or "")[-1500:]
    err = (p.stderr or "")[-800:]
    if tail:
        log(f"  stdout尾: {tail.strip().splitlines()[-6:]}")
    if err.strip() and p.returncode != 0:
        log(f"  stderr尾: {err.strip().splitlines()[-6:]}")
    return p.returncode


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wait", type=int, default=1800, help="最长等待秒数")
    ap.add_argument("--interval", type=int, default=30)
    a = ap.parse_args()

    t0 = time.time()
    ok, detail = healthy()
    while not ok and time.time() - t0 < a.wait:
        time.sleep(a.interval)
        ok, detail = healthy()
    if not ok:
        log(f"TIMEOUT 等待 {a.wait}s 仍未就绪：{detail}")
        (OUT / "GPU-NOT-READY.txt").write_text(
            f"waited {a.wait}s, last={detail}\n", encoding="utf-8")
        return 2
    log(f"6017 就绪（等待 {time.time() - t0:.0f}s）：{detail}")

    # 清掉 precheck 残留
    for p in E.glob("_precheck*"):
        p.unlink(missing_ok=True)

    items = "_wp7_e198/eval-100/eval-100-set.jsonl"
    runs = "_wp7_e198/eval-100/runs/s1-rag-lightrag"
    py = sys.executable

    rc = run([py, "_wp7_e198/run_s1_rag_eval_wp7.py", "--arm", "lightrag",
              "--items-file", items, "--max-steps", "8"], "run-answers")
    if rc != 0:
        log(f"!! runner rc={rc}，仍继续尝试评分（可能只有部分条目）")

    rc2 = run([py, "score_s1_eval_v2.py", "--no-selftest", "--items-file", items,
               "--runs-root", runs,
               "--out-prefix", "_wp7_e198/eval-100/agent-score-s1-100"], "score-project")
    if rc2 != 0:
        log("!! 项目评分器失败，停止")
        return 3

    run([py, "_wp7_e198/score_dual.py"], "score-dual")
    run([py, "_wp7_e198/render_report.py"], "render-report")
    s = json.loads((E / "summary.json").read_text("utf-8"))
    log(f"完成：主判定 {s['primary']['verdict']}；"
        f"r_citation 严格 {s['primary']['numerator']}/{s['primary']['denominator']} = "
        f"{s['primary']['value']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
