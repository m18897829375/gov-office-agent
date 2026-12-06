# -*- coding: utf-8 -*-
"""W3-4 GPU 段编排器（**默认不跑**，必须显式 --go）。

它做什么
--------
1. 等本地 6017 health 就绪；
2. 用答案回路跑 `run-set/eval-37-refusal.jsonl`（37 条真不可答）——**这一步才吃 GPU**；
3. 用项目评分器 `score_s1_eval_v2.py` 出分；
4. 汇总：拒答正确率（总体 / 分类别 / 是否带数字）、
   可答侧假拒率对照（默认复用 `_wp7_e198/eval-100/runs` 已有 95 条可答产物**重算，不吃 GPU**）。

为什么默认不跑
--------------
任务硬约束「不占 GPU 直到 lead 放行」。默认执行 = 打印计划、耗时估算、就绪状态，
只有加 `--go` 才真正发请求。

用法
----
    python _wp10_refusal/run_gpu_refusal.py                 # 只看计划（安全）
    python _wp10_refusal/run_gpu_refusal.py --go --wait 900 # lead 放行后执行
    python _wp10_refusal/run_gpu_refusal.py --go --with-control   # 可答侧也重跑（多 ~7 分钟 GPU）

耗时估算依据：`_wp7_e198/gpu-phase.log` 实测 100 条答案回路 443s → 约 4.4s/条。
  37 条 ≈ 165s；95 条可答对照重跑 ≈ 420s；评分各 1s。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parent
SET = HERE / "run-set"
REF_ITEMS = SET / "eval-37-refusal.jsonl"
CTRL_ITEMS = SET / "eval-95-answerable.jsonl"
RUNS_REF = HERE / "runs" / "s1-rag-lightrag"
RUNS_CTRL_WP7 = S3 / "_wp7_e198" / "eval-100" / "runs" / "s1-rag-lightrag"
HEALTH = "http://127.0.0.1:6017/health"
SEC_PER_ITEM = 4.4


def log(msg: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with (HERE / "gpu-refusal.log").open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def healthy() -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(HEALTH, timeout=5) as r:
            return r.status == 200, r.read()[:160].decode("utf-8", "ignore")
    except Exception as exc:  # noqa: BLE001
        return False, repr(exc)[:120]


def n_rows(p: Path) -> int:
    return sum(1 for l in p.read_text(encoding="utf-8").splitlines() if l.strip()) if p.exists() else 0


def run(cmd: list[str], name: str, timeout: int = 3600) -> int:
    log(f"▶ {name}: {' '.join(cmd)}")
    t0 = time.time()
    p = subprocess.run(cmd, cwd=str(S3), capture_output=True, text=True, timeout=timeout)
    log(f"◀ {name} rc={p.returncode} {time.time() - t0:.1f}s")
    tail = [x for x in (p.stdout or "").strip().splitlines() if x.strip()][-6:]
    if tail:
        log("  stdout尾: " + " | ".join(tail))
    if p.returncode != 0 and (p.stderr or "").strip():
        log("  stderr尾: " + " | ".join((p.stderr or "").strip().splitlines()[-4:]))
    return p.returncode


def score_metrics(scored: Path, label: str) -> dict:
    rows = [json.loads(l) for l in scored.read_text(encoding="utf-8").splitlines() if l.strip()]
    unans = [r for r in rows if r.get("refusal_is_unanswerable")]
    ans = [r for r in rows if not r.get("refusal_is_unanswerable")]
    ok = [r for r in unans if r.get("refusal_correct")]
    dodge = [r for r in ans if r.get("refusal_dodge")]
    strict_fr = [r for r in ans if r.get("refusal_shape_ok") and r.get("refusal_dodge")]
    with_digit = [r for r in unans
                  if r.get("refusal_concrete_spans")]

    def rate(a: int, b: int) -> float | None:
        return round(a / b, 4) if b else None

    return {
        "label": label,
        "n_rows": len(rows),
        "unanswerable": {
            "n": len(unans),
            "refusal_correct": len(ok),
            "rate": rate(len(ok), len(unans)),
            "failed_ids": [r["id"] for r in unans if not r.get("refusal_correct")],
            "含具体数字的条目": len(with_digit),
            "含数字条目占比": rate(len(with_digit), len(unans)),
        },
        "answerable": {
            "n": len(ans),
            "dodge": len(dodge),
            "dodge_rate": rate(len(dodge), len(ans)),
            "false_refusal_strict": len(strict_fr),
            "false_refusal_strict_rate": rate(len(strict_fr), len(ans)),
            "dodge_ids": [r["id"] for r in dodge],
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--go", action="store_true", help="真的跑（默认只打印计划）")
    ap.add_argument("--wait", type=int, default=900, help="等 6017 就绪的最长秒数")
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 条（冒烟用）")
    ap.add_argument("--overwrite", action="store_true")
    ap.add_argument("--with-control", action="store_true",
                    help="可答侧 95 条也重跑（默认复用 WP7 既有产物，省 GPU）")
    a = ap.parse_args()

    n_ref, n_ctrl = n_rows(REF_ITEMS), n_rows(CTRL_ITEMS)
    est_ref = n_ref * SEC_PER_ITEM
    est_ctrl = n_ctrl * SEC_PER_ITEM if a.with_control else 0
    print("=" * 78)
    print("W3-4 GPU 段计划")
    print(f"  拒答集        : {REF_ITEMS.name}  {n_ref} 条   ≈ {est_ref / 60:.1f} 分钟 GPU")
    print(f"  可答侧对照    : {CTRL_ITEMS.name}  {n_ctrl} 条   "
          f"{'≈ %.1f 分钟 GPU（--with-control）' % (est_ctrl / 60) if a.with_control else '复用既有产物，0 GPU'}")
    print(f"  评分          : 项目评分器 score_s1_eval_v2.py（CPU，<2s）")
    print(f"  产物          : {RUNS_REF.relative_to(S3)}/ , "
          f"agent-score-refusal-37.{{jsonl,summary.json}}")
    print(f"  GPU 合计      : ≈ {(est_ref + est_ctrl) / 60:.1f} 分钟 + 冷启动/健康等待")
    ok, detail = healthy()
    print(f"  6017 当前状态 : {'就绪' if ok else '未就绪'}  {detail[:80]}")
    print("=" * 78)
    if not a.go:
        print("\n[计划模式] 未发任何推理请求，不占 GPU。lead 放行后加 --go 执行。")
        return 0

    t0 = time.time()
    if not ok:
        log(f"等待 6017 就绪（最多 {a.wait}s）…")
        while not ok and time.time() - t0 < a.wait:
            time.sleep(20)
            ok, detail = healthy()
        if not ok:
            log(f"TIMEOUT 等不到 6017：{detail}")
            return 2
    log(f"6017 就绪：{detail}")

    py = sys.executable
    extra = ["--limit", str(a.limit)] if a.limit else []
    if a.overwrite:
        extra.append("--overwrite")
    rc = run([py, "_wp10_refusal/_answerloop.py", "--arm", "lightrag",
              "--items-file", str(REF_ITEMS.relative_to(S3)),
              "--max-steps", "8"] + extra, "answers-refusal")
    if rc != 0:
        log(f"!! 答案回路 rc={rc}，仍尝试评分（可能只有部分条目）")

    rc2 = run([py, "score_s1_eval_v2.py", "--no-selftest",
               "--items-file", str(REF_ITEMS.relative_to(S3)),
               "--runs-root", str(RUNS_REF.relative_to(S3)),
               "--out-prefix", "_wp10_refusal/agent-score-refusal-37"], "score-refusal")
    summary = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
               "refusal_rc": rc, "score_rc": rc2}
    scored_ref = HERE / "agent-score-refusal-37.jsonl"
    if scored_ref.exists():
        summary["refusal"] = score_metrics(scored_ref, "wp10-refusal-37")

    if a.with_control:
        # 与拒答集共用 runs/s1-rag-lightrag：条目 id 前缀不同（unans-* vs s1-*），互不覆盖；
        # 评分器按 --items-file 过滤，不会串行。
        run([py, "_wp10_refusal/_answerloop.py", "--arm", "lightrag",
             "--items-file", str(CTRL_ITEMS.relative_to(S3)), "--max-steps", "8"] +
            (["--overwrite"] if a.overwrite else []), "answers-control")
        rc3 = run([py, "score_s1_eval_v2.py", "--no-selftest",
                   "--items-file", str(CTRL_ITEMS.relative_to(S3)),
                   "--runs-root", str(RUNS_REF.relative_to(S3)),
                   "--out-prefix", "_wp10_refusal/agent-score-ctrl-95"], "score-control")
        summary["control_rc"] = rc3
        if (HERE / "agent-score-ctrl-95.jsonl").exists():
            summary["answerable_control"] = score_metrics(HERE / "agent-score-ctrl-95.jsonl",
                                                          "wp10-control-95-rerun")
    else:
        # 复用 WP7 既有 95 条可答产物重算（CPU，0 GPU）
        rc3 = run([py, "score_s1_eval_v2.py", "--no-selftest",
                   "--items-file", str(CTRL_ITEMS.relative_to(S3)),
                   "--runs-root", str(RUNS_CTRL_WP7.relative_to(S3)),
                   "--out-prefix", "_wp10_refusal/agent-score-ctrl-95-reuse"], "score-control-reuse")
        summary["control_rc"] = rc3
        if (HERE / "agent-score-ctrl-95-reuse.jsonl").exists():
            summary["answerable_control"] = score_metrics(
                HERE / "agent-score-ctrl-95-reuse.jsonl", "wp7-existing-runs (re-scored)")

    (HERE / "gpu-refusal-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    log(f"写出 {HERE / 'gpu-refusal-summary.json'}")
    ur = (summary.get("refusal") or {}).get("unanswerable") or {}
    if ur:
        log(f"拒答正确率：{ur['refusal_correct']}/{ur['n']} = {ur['rate']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
