# -*- coding: utf-8 -*-
"""回归 2 条重跑定性（WP6 E197）：s3-dc-0030 / s3-dc-0032 各 3 次单条运行。

只调用既有 runner（不改一行代码）：
    python run_agent_eval_v5.py --engine dsh --ids <id> --overwrite --out-root <run dir>
其余参数全部走 runner 默认（--max-steps 10 / --timeout 300 / --items-file s3-eval-set-v2.jsonl
/ --endpoint 127.0.0.1:6017），与 live-revC 全量跑同一代码同一参数。

每次运行落盘：
    <run dir>/s3-dc-00XX/{output.md,structured.json,meta.json,trajectory.json}   # runner 原生产物
    <run dir>/run_meta.json                                                   # 本次运行的 exit/耗时/命令/GPU 快照
    <run dir>/stdout.txt                                                      # runner 原始 stdout
顶层 results.json / RESULT.md 由 summarize 产出。

判定口径与 score_agent_eval_v5.parse_fail_of 完全一致（同一函数，import 复用）：
    parse_fail = trajectory.json 含 "<tool_call" 或 "recovered_tool_call"，或
                 meta.recovered_calls != 0
"""
import json
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parent.parent
RUNNER = S3 / "run_agent_eval_v5.py"
IDS = ["s3-dc-0030", "s3-dc-0032"]
REPS = 3
ENDPOINT_HEALTH = "http://127.0.0.1:6017/health"
ENDPOINT_METRICS = "http://127.0.0.1:6017/metrics"

sys.path.insert(0, str(S3))
from score_agent_eval_v5 import parse_fail_of  # noqa: E402  同一份判定代码


def gpu_snapshot() -> dict:
    snap = {}
    try:
        with urllib.request.urlopen(ENDPOINT_HEALTH, timeout=5) as r:
            snap["health"] = r.status
    except Exception as exc:  # noqa: BLE001
        snap["health"] = f"FAIL {type(exc).__name__}"
    try:
        with urllib.request.urlopen(ENDPOINT_METRICS, timeout=8) as r:
            txt = r.read().decode("utf-8", "replace")
        for line in txt.splitlines():
            if line.startswith("vllm:num_requests_running{") or \
               line.startswith("vllm:num_requests_waiting{"):
                k, v = line.rsplit(" ", 1)
                snap[k] = float(v)
    except Exception as exc:  # noqa: BLE001
        snap["metrics"] = f"FAIL {type(exc).__name__}"
    return snap


def bare_tool_call_steps(traj_path: Path):
    """返回 [(step, note, content_len, finish_reason)] —— 出现裸 <tool_call> 的步。"""
    d = json.loads(traj_path.read_text("utf-8"))
    hits = []
    for st in d.get("trajectory") or []:
        c = st.get("content") or ""
        if "<tool_call" in c:
            hits.append({"step": st.get("step"), "note": st.get("note"),
                         "content_len": len(c), "finish_reason": st.get("finish_reason"),
                         "tool_calls": st.get("tool_calls"),
                         "head": c[:80]})
    return d, hits


def main() -> int:
    runs = []
    for pid in IDS:
        for rep in range(1, REPS + 1):
            tag = f"{pid}-r{rep}"
            out_dir = HERE / tag
            out_dir.mkdir(parents=True, exist_ok=True)
            cmd = [sys.executable, "run_agent_eval_v5.py", "--engine", "dsh",
                   "--ids", pid, "--overwrite", "--out-root", str(out_dir)]
            before = gpu_snapshot()
            t0 = time.time()
            proc = subprocess.run(cmd, cwd=str(S3), text=True, encoding="utf-8",
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            elapsed = round(time.time() - t0, 1)
            after = gpu_snapshot()
            (out_dir / "stdout.txt").write_text(proc.stdout or "", encoding="utf-8")

            item_dir = out_dir / pid
            meta_p = item_dir / "meta.json"
            traj_p = item_dir / "trajectory.json"
            rec = {"tag": tag, "id": pid, "rep": rep,
                   "cmd": " ".join(cmd), "exit": proc.returncode,
                   "wall_s": elapsed, "gpu_before": before, "gpu_after": after,
                   "runner_stdout": (proc.stdout or "").strip().splitlines()[-3:]}
            if meta_p.exists():
                meta = json.loads(meta_p.read_text("utf-8"))
                pf = parse_fail_of(out_dir, pid, meta)
                traj_d, hits = bare_tool_call_steps(traj_p)
                out_txt = (item_dir / "output.md").read_text("utf-8") if (item_dir / "output.md").exists() else ""
                rec.update({
                    "meta_present": True,
                    "run_class": meta.get("run_class"),
                    "parse_fail": pf["parse_fail"],
                    "parse_fail_detail": pf,
                    "steps": meta.get("steps"),
                    "checks": meta.get("checks"),
                    "final_chars": meta.get("final_chars"),
                    "final_chars_recount": len(out_txt.strip()),
                    "style": meta.get("style"), "style_rule": meta.get("style_rule"),
                    "kind": meta.get("kind"),
                    "recovered_calls": meta.get("recovered_calls"),
                    "force_delivered": meta.get("force_delivered"),
                    "degraded": meta.get("degraded"),
                    "truncation_steps": meta.get("truncation_steps"),
                    "traj_len": len(traj_d.get("trajectory") or []),
                    "bare_tool_call_hits": hits,
                    "bare_tool_call_count": len(hits),
                    "bare_tool_call_steps": [h["step"] for h in hits],
                    "final_matches_revC_chars": None,
                })
            else:
                rec.update({"meta_present": False, "parse_fail": None,
                            "run_class": None, "bare_tool_call_count": None})
            (out_dir / "run_meta.json").write_text(
                json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
            runs.append(rec)
            print(f"[{tag}] exit={rec['exit']} run_class={rec.get('run_class')} "
                  f"parse_fail={rec.get('parse_fail')} steps={rec.get('steps')} "
                  f"chars={rec.get('final_chars')} bare_tc={rec.get('bare_tool_call_steps')} "
                  f"{elapsed}s", flush=True)

    summary = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "runner": str(RUNNER),
        "runner_mtime": datetime.fromtimestamp(RUNNER.stat().st_mtime).isoformat(timespec="seconds"),
        "params": "runner 默认（--engine dsh --max-steps 10 --timeout 300 "
                  "--items-file s3-eval-set-v2.jsonl --endpoint 127.0.0.1:6017/v1/chat/completions）",
        "ids": IDS, "reps": REPS,
        "runs": runs,
        "n_runs": len(runs),
        "n_parse_fail": sum(1 for r in runs if r.get("parse_fail") is True),
        "n_bare_tc": sum(1 for r in runs if (r.get("bare_tool_call_count") or 0) > 0),
        "all_clean": all(r.get("parse_fail") is False and (r.get("bare_tool_call_count") == 0)
                         for r in runs),
    }
    (HERE / "results.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("n_runs", "n_parse_fail", "n_bare_tc",
                                              "all_clean")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
